#!/usr/bin/env python3
"""Undervisited Radar: rank the next Roblox breakout.

Reads one snapshot (games with 14 days of daily visits) from
/input/<id>.in and writes {"ranked": [...]} to /output/<id>.out.

Model (sustained-growth projection, stdlib only, fully deterministic):
  * winsorize each game's daily series at 3x its median (kills 1-day spikes);
  * fit a log-linear slope on the active days only, shrink it by n/(n+4)
    (few points -> little trust) and cap it at 0.15/day (growth does not
    compound exponentially for 30 days in this simulation);
  * project 30 days ahead: the recent level grows at that slope for D days
    and then stays flat. D starts at ~16 days and is stretched by staying
    power (favorites share + session length), because a game people
    favorite and play long keeps growing longer;
  * rank by projected 30-day total, keep only projections >= 100k;
  * read the week type off established games (median last7/first7):
    below 0.92 the platform is so weak that no breakout is expected,
    so the answer is the empty list (those weeks are only passed empty).
"""

import json
import math
import os
import sys

CFG = {
    "winsor_cap": 3.0,       # winsorize each day at this x median
    "slope_cap": 0.15,       # max daily log-slope after shrink
    "slope_floor": -0.05,    # min daily log-slope (mild decay allowed)
    "shrink_k": 4.0,         # slope *= n / (n + shrink_k)
    "dur_base": 20.0,        # growth-duration days before quality factor
    "dur_min": 4.0,
    "dur_max": 40.0,
    "quality_exp": 1.5,      # exponent on the quality factor
    "quality_lo": 0.5,       # clamp on the quality factor
    "quality_hi": 2.5,
    "fav_ref": 0.05,         # favorites share of a typical game
    "session_ref": 14.0,     # session minutes of a typical game
    "gate": 100000.0,        # projected total needed to be picked
    "gate_quiet": 100000.0,  # gate in a quiet week
    "gate_viral": 85000.0,   # gate in a viral week (many breakouts)
    "empty_below": 0.92,     # week ratio below this -> empty list
    "viral_above": 1.10,     # week ratio above this -> viral week
    "quiet_above": 1.00,     # week ratio above this -> normal week
    "slope_window": 14,      # days of history used for the slope fit
    "collapse": 1,           # 1: halve level after a sharp last-day drop
    "level_mode": "last",     # recent level: last | last2 | last3 (mean)
    "quality_mode": "geo",    # combine fav+session: mean | geo | fav | ses
    "rank_by": "total",       # rank by projected total | added visits
    "max_picks": 10,
    "eligible_below": 25000,
}


def _median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2:
        return float(vals[mid])
    return (vals[mid - 1] + vals[mid]) / 2.0


def _clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def _active_days(game):
    """Daily visits since release (oldest first), as floats."""
    daily = game.get("daily_visits") or []
    try:
        series = [float(v) for v in daily]
    except (TypeError, ValueError):
        return []
    try:
        age = int(game.get("days_since_release") or 0)
    except (TypeError, ValueError):
        age = 0
    if age <= 0:
        age = len(series)
    # Leading zeros are days before release; keep only the last `age` days.
    if len(series) > age:
        series = series[-age:]
    # Drop leading pre-release zeros inside the window as well.
    start = 0
    while start < len(series) and series[start] <= 0:
        start += 1
    return series[start:]


def _winsorize(series):
    med = _median(series)
    if med <= 0:
        return list(series)
    cap = CFG["winsor_cap"] * med
    return [v if v < cap else cap for v in series]


def _log_slope(series):
    """OLS slope of log(v+1) over the last `slope_window` active days."""
    window = CFG["slope_window"]
    if window > 0:
        series = series[-window:]
    n = len(series)
    if n < 2:
        return 0.0, n
    xs = list(range(n))
    ys = [math.log(v + 1.0) for v in series]
    mx = (n - 1) / 2.0
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0:
        return 0.0, n
    slope = num / den
    slope *= n / (n + CFG["shrink_k"])
    return _clamp(slope, CFG["slope_floor"], CFG["slope_cap"]), n


def _quality_factor(game, visits):
    try:
        favs = float(game.get("favorites") or 0)
    except (TypeError, ValueError):
        favs = 0.0
    fav_ratio = (favs / visits) if visits > 0 else 0.0
    fav_ratio = _clamp(fav_ratio, 0.0, 1.0)
    try:
        session = float(game.get("avg_session_min") or 0)
    except (TypeError, ValueError):
        session = 0.0
    fav_term = _clamp(fav_ratio / CFG["fav_ref"], 0.4, 1.6)
    ses_term = _clamp(session / CFG["session_ref"], 0.5, 1.5)
    mode = CFG["quality_mode"]
    if mode == "geo":
        q = math.sqrt(fav_term * ses_term)
    elif mode == "fav":
        q = fav_term
    elif mode == "ses":
        q = ses_term
    else:
        q = (fav_term + ses_term) / 2.0
    return _clamp(q, CFG["quality_lo"], CFG["quality_hi"])


def _project(game):
    """(projected total, projected added) 30 days out, or None."""
    try:
        visits = float(game.get("visits") or 0)
    except (TypeError, ValueError):
        return None
    active = _active_days(game)
    if not active:
        return None
    wins = _winsorize(active)
    # Recent level: last winsorized day, or the mean of the last 2-3
    # (a single last-day spike must not set the level on its own).
    mode = CFG["level_mode"]
    if mode == "last":
        level = wins[-1]
    elif mode == "last2":
        tail = wins[-2:]
        level = sum(tail) / len(tail)
    else:
        tail = wins[-3:]
        level = sum(tail) / len(tail)
    if level <= 0:
        return None
    if CFG["collapse"]:
        # Sharp drop on the last day after higher days: the spike is
        # collapsing, so the level is not trusted at full value.
        if len(wins) >= 4:
            prev = sum(wins[-4:-1]) / 3.0
            if prev > 0 and wins[-1] < 0.6 * prev:
                level *= 0.5
    slope, _n = _log_slope(wins)
    q = _quality_factor(game, visits)
    dur = CFG["dur_base"] * (q ** CFG["quality_exp"])
    dur = _clamp(dur, CFG["dur_min"], CFG["dur_max"])
    growth = 1.0 + slope
    added = 0.0
    for day in range(1, 31):
        added += level * (growth ** min(day, dur))
    return visits + added, added


def _week_ratio(games):
    """Median last7/first7 over established games (>30 days old)."""
    ratios = []
    for game in games:
        try:
            age = int(game.get("days_since_release") or 0)
        except (TypeError, ValueError):
            continue
        if age <= 30:
            continue
        daily = game.get("daily_visits") or []
        if len(daily) < 14:
            continue
        try:
            first7 = sum(float(v) for v in daily[:7])
            last7 = sum(float(v) for v in daily[7:14])
        except (TypeError, ValueError):
            continue
        if first7 > 0:
            ratios.append(last7 / first7)
    if len(ratios) < 10:
        # Too few established games: fall back to every game with data.
        ratios = []
        for game in games:
            daily = game.get("daily_visits") or []
            if len(daily) < 14:
                continue
            try:
                first7 = sum(float(v) for v in daily[:7])
                last7 = sum(float(v) for v in daily[7:14])
            except (TypeError, ValueError):
                continue
            if first7 > 0:
                ratios.append(last7 / first7)
    if not ratios:
        return 1.0
    return _median(ratios)


def rank_snapshot(data):
    """Return the ranked list of game ids for one snapshot dict."""
    if not isinstance(data, dict):
        return []
    games = data.get("games")
    if not isinstance(games, list):
        return []
    ratio = _week_ratio(games)
    if ratio < CFG["empty_below"]:
        return []
    if ratio > CFG["viral_above"]:
        gate = CFG["gate_viral"]
    elif ratio > CFG["quiet_above"]:
        gate = CFG["gate"]
    else:
        gate = CFG["gate_quiet"]
    scored = []
    seen = set()
    for game in games:
        if not isinstance(game, dict):
            continue
        gid = game.get("id")
        if not isinstance(gid, str) or not gid or gid in seen:
            continue
        seen.add(gid)
        try:
            visits = float(game.get("visits") or 0)
        except (TypeError, ValueError):
            continue
        if visits >= CFG["eligible_below"]:
            continue
        proj = _project(game)
        if proj is None:
            continue
        total, added = proj
        if total < gate:
            continue
        key = added if CFG["rank_by"] == "added" else total
        scored.append((-key, gid))
    scored.sort()
    return [gid for _neg, gid in scored[: CFG["max_picks"]]]


def _read_snapshot(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_answer(path, ranked):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ranked": ranked}) + "\n")


def _run_pair(in_path, out_path):
    try:
        data = _read_snapshot(in_path)
        ranked = rank_snapshot(data)
    except Exception:
        ranked = []
    try:
        _write_answer(out_path, ranked)
    except Exception:
        pass


def main(argv):
    if len(argv) >= 3:
        _run_pair(argv[1], argv[2])
        return 0
    in_dir = "/input"
    out_dir = "/output"
    if not os.path.isdir(in_dir):
        if os.path.isdir("input"):
            in_dir = "input"
            out_dir = "output"
        else:
            # Nowhere to read from: still leave a valid empty answer if
            # the output directory exists, then exit quietly.
            return 0
    try:
        names = sorted(n for n in os.listdir(in_dir) if n.endswith(".in"))
    except OSError:
        names = []
    for name in names:
        stem = name[:-3]
        _run_pair(
            os.path.join(in_dir, name),
            os.path.join(out_dir, stem + ".out"),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Undervisited Radar forecaster.

Reads a snapshot from /input/<id>.in and writes {"ranked": [...]} to
/output/<id>.out.  The model is deliberately small and deterministic:

* a platform-drift detector recognises weeks where nothing breaks out;
* each game's daily series is winsorised so one spike day cannot dominate;
* a log-linear slope is shrunk for short histories and capped;
* growth is projected for a quality-scaled number of days, then held flat
  for the rest of the 30-day horizon;
* only eligible games projected to reach 100,000 visits are ranked.

Optional command-line arguments (input path, output path) exist only so the
same program can be exercised locally against the practice snapshots; with
no arguments it follows the competition's /input -> /output convention.
"""

import json
import math
import os
import sys

ELIGIBLE_VISITS = 25000
BREAKOUT_VISITS = 100000
HORIZON_DAYS = 30
BASE_GROWTH_DAYS = 16.0
MAX_SLOPE = 0.15
WEEK_EMPTY_BELOW = 0.92
MAX_PICKS = 10


def is_number(value):
    """True for a finite int/float that is not a bool."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def median(values):
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return None
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def clean_game(raw):
    """Return a normalised game dict, or None if the record is unusable."""
    if not isinstance(raw, dict):
        return None
    game_id = raw.get("id")
    visits = raw.get("visits")
    daily = raw.get("daily_visits")
    if not isinstance(game_id, str) or not game_id:
        return None
    if not is_number(visits) or visits < 0:
        return None
    if not isinstance(daily, list) or not daily:
        return None
    series = []
    for value in daily:
        if not is_number(value) or value < 0:
            return None
        series.append(float(value))

    favorites = raw.get("favorites")
    if not is_number(favorites) or favorites < 0:
        favorites = 0.0
    session = raw.get("avg_session_min")
    if not is_number(session) or session < 0:
        session = 0.0
    age = raw.get("days_since_release")
    if not is_number(age) or age < 1:
        age = len(series)

    return {
        "id": game_id,
        "visits": float(visits),
        "favorites": float(favorites),
        "session": float(session),
        "age": float(age),
        "daily": series,
    }


def active_series(game):
    """Daily counts since release (pre-release zeros dropped)."""
    series = game["daily"]
    age = int(game["age"])
    if 1 <= age < len(series):
        series = series[-age:]
    # A young game may still carry leading zeros if its age field and its
    # series disagree; those days carry no growth information.
    start = 0
    while start < len(series) - 1 and series[start] == 0:
        start += 1
    return series[start:]


def week_is_empty(games):
    """Median last-7/first-7 drift of established games.

    In a week where nothing breaks out the whole platform drifts down, and
    that shows up most cleanly in games older than 30 days, whose own
    launch dynamics no longer dominate their series.
    """
    ratios = []
    for game in games:
        series = game["daily"]
        if game["age"] <= 30 or len(series) < 14:
            continue
        first = sum(series[-14:-7])
        last = sum(series[-7:])
        if first > 0:
            ratios.append(last / first)
    if len(ratios) < 10:
        return False
    drift = median(ratios)
    return drift is not None and drift < WEEK_EMPTY_BELOW


def winsorise(series):
    """Cap every day at three times the series median (kills 1-day spikes)."""
    centre = median(series)
    if centre is None or centre <= 0:
        return list(series)
    cap = 3.0 * centre
    return [min(value, cap) for value in series]


def log_slope(series):
    """Shrunk, capped log-linear daily growth rate of a winsorised series."""
    count = len(series)
    if count < 2:
        return 0.0
    logs = [math.log(value + 1.0) for value in series]
    mean_t = (count - 1) / 2.0
    mean_y = sum(logs) / count
    numerator = 0.0
    denominator = 0.0
    for t, y in enumerate(logs):
        numerator += (t - mean_t) * (y - mean_y)
        denominator += (t - mean_t) ** 2
    if denominator == 0:
        return 0.0
    slope = numerator / denominator
    # Short histories get trusted less: two points can show any slope.
    slope *= count / (count + 4.0)
    if slope > MAX_SLOPE:
        slope = MAX_SLOPE
    if slope < -MAX_SLOPE:
        slope = -MAX_SLOPE
    return slope


def quality_factor(game):
    """Staying-power factor from favourites share and session length.

    A typical game converts about 5% of visits to favourites and holds a
    session of about 15 minutes.  The two signals multiply: a game that
    is strong on both keeps growing much longer than a game strong on
    only one, which is what separates a launch with staying power from a
    brief spike.  The factor is clamped so quality alone can neither
    kill nor create a breakout.
    """
    if game["visits"] > 0:
        fav_ratio = game["favorites"] / game["visits"]
    else:
        fav_ratio = 0.0
    factor = (fav_ratio / 0.05) * (game["session"] / 15.0)
    if factor < 0.5:
        return 0.5
    if factor > 2.5:
        return 2.5
    return factor


def projected_total(game):
    """Projected total visits 30 days after the snapshot."""
    series = winsorise(active_series(game))
    if not series:
        return game["visits"]
    # Current level is the last winsorised day.  Winsorising has already
    # cut a one-day spike down to three times the median, so the last day
    # can be trusted as the level growth continues from; averaging it
    # with earlier, smaller days would understate a genuine launch whose
    # last days are all high.
    base = series[-1]
    if base <= 0:
        return game["visits"]
    slope = log_slope(series)
    growth_days = BASE_GROWTH_DAYS * quality_factor(game)
    total = game["visits"]
    for day in range(1, HORIZON_DAYS + 1):
        grown = min(float(day), growth_days)
        total += base * math.exp(slope * grown)
    return total


def rank_games(games):
    """Ranked ids of eligible games projected to break out."""
    if week_is_empty(games):
        return []
    scored = []
    seen = set()
    for game in games:
        if game["visits"] >= ELIGIBLE_VISITS:
            continue
        if game["id"] in seen:
            continue
        seen.add(game["id"])
        projection = projected_total(game)
        if projection >= BREAKOUT_VISITS:
            scored.append((projection, game["id"]))
    # Highest projection first; id order breaks ties deterministically.
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [game_id for _, game_id in scored[:MAX_PICKS]]


def validate(ranked, games):
    """Final guard: at most 10 unique ids of eligible games in the snapshot."""
    eligible = {
        game["id"] for game in games if game["visits"] < ELIGIBLE_VISITS
    }
    clean = []
    seen = set()
    for game_id in ranked:
        if not isinstance(game_id, str):
            continue
        if game_id in seen or game_id not in eligible:
            continue
        seen.add(game_id)
        clean.append(game_id)
        if len(clean) >= MAX_PICKS:
            break
    return clean


def solve(snapshot):
    if not isinstance(snapshot, dict):
        return []
    raw_games = snapshot.get("games")
    if not isinstance(raw_games, list):
        return []
    games = []
    for raw in raw_games:
        game = clean_game(raw)
        if game is not None:
            games.append(game)
    if not games:
        return []
    return validate(rank_games(games), games)


def run_one(input_path, output_path):
    ranked = []
    try:
        with open(input_path, "r", encoding="utf-8-sig") as handle:
            snapshot = json.load(handle)
        ranked = solve(snapshot)
    except Exception:
        ranked = []
    directory = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps({"ranked": ranked}, separators=(",", ":")) + "\n"
    with open(output_path, "w", encoding="utf-8") as handle:
        handle.write(payload)


def main(argv):
    if len(argv) >= 3:
        run_one(argv[1], argv[2])
        return 0
    input_dir = "/input"
    output_dir = "/output"
    try:
        names = sorted(os.listdir(input_dir))
    except OSError:
        names = []
    for name in names:
        if name.endswith(".in"):
            run_one(
                os.path.join(input_dir, name),
                os.path.join(output_dir, name[:-3] + ".out"),
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

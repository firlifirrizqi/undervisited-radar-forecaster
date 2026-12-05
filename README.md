# Undervisited Radar Forecaster

[![Undervisited Radar](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/firlifirrizqi/undervisited-radar-forecaster/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/firlifirrizqi/undervisited-radar-forecaster/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

**Sustained-growth breakout forecaster** for the Undervisited Radar bounty: given one
snapshot of Roblox games (each with 14 days of daily visits), rank the eligible games
(under 25,000 total visits) most likely to pass 100,000 visits within the next 30 days.

## How it works (`main.py`, Python 3 stdlib only, deterministic)

1. **Winsorize** each game's daily series at 3× its median — a single-day spike
   (90 such games in the practice data, only 6 broke out) cannot dominate.
2. **Log-linear slope** on the active days only, shrunk by `n/(n+4)` (few points,
   little trust) and capped at 0.15/day — growth does not compound
   exponentially for 30 days.
3. **30-day projection**: the recent (winsorized) level grows at that slope for
   **D days, then stays flat**. D starts at 20 days and is stretched by staying
   power — the geometric mean of the favorites-share and session-length terms —
   because games people favorite and play long keep growing longer.
4. **Collapse guard**: if the last day drops sharply after higher days, the
   level is halved — the spike is fading, not launching.
5. **Week-type detector**: median last7/first7 over established games. Below
   0.92 the platform is so weak no breakout is expected, so the answer is the
   **empty list** (those weeks are only passed empty). Viral weeks (>1.10) use
   a lower gate (85k) since 11–18 games break out.
6. Rank by projected total, keep only projections ≥ 100k, at most 10 picks.

## Run it

The grader runs one case per invocation: it reads `/input/<id>.in` and the
program writes `/output/<id>.out`. For local testing pass the files directly:

```sh
python3 main.py <input-file> <output-file>
```

## Validation (official kit checker, 12 practice weeks + ex1)

| | |
|---|---|
| Dev points | **92 / 100** (12 of 13 cases pass; ex1 = 1.000) |
| Practice mean score | **0.751** (12/12 ≥ 0.2, 11/12 ≥ 0.4, 8/12 ≥ 0.6) |
| Weeks with no breakout | **3/3 = 1.000** (empty list, as required) |
| Only miss | p01 = 0.387 (quiet week, 2 breakouts — the known hard case) |
| Leave-one-week-out | re-gridding on 11 weeks and scoring the held-out week (see run log) |
| Determinism | byte-identical outputs over repeated runs |
| Runtime | 0.04–0.12 s per case (cap: 2 s, interpreter start included) |
| Robustness | malformed JSON, missing fields, duplicate ids, all-ineligible, newborn games — always writes a valid legal answer, never crashes |

Naive baselines on the same 12 weeks score 0.02–0.11 (ranking by last-day,
last-7, raw growth or raw slope) — below even the empty list (0.25).

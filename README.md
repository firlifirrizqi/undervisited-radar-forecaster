[![make.fun · u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/firlifirrizqi/undervisited-radar-forecaster/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard)
[![reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/firlifirrizqi/undervisited-radar-forecaster/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

# Undervisited Radar Forecaster

A small, deterministic Python 3 program (standard library only) that ranks
the games under 25,000 visits most likely to pass 100,000 visits within
30 days of a snapshot.

## How it works

1. **Week detector.** The median last-7-days / first-7-days drift of
   established games (older than 30 days) reveals the kind of week. When
   the whole platform is drifting down hard, nothing breaks out and the
   program answers with an empty list instead of guessing.
2. **Winsorised growth.** Each game's daily series is capped at three
   times its own median, so a one-day spike cannot masquerade as growth.
   A log-linear slope is fitted to the capped series, shrunk for short
   histories, and capped at 0.15 per day.
3. **Growth duration, not endless growth.** The slope is projected for a
   limited number of days — a 16-day base scaled by a staying-power
   factor built from the favourites share and the average session
   length, clamped to 0.5–2.5 — and then held flat for the rest of the
   30-day horizon. Games whose projected total reaches 100,000 visits
   are ranked, strongest first, at most ten of them.

Malformed snapshots produce an empty ranking rather than a crash, and the
output is validated (at most ten unique ids of eligible games) before it
is written.

## Running

With no arguments the program reads `/input/<id>.in` and writes
`/output/<id>.out` for every test file present, as the competition
requires. For local checks, explicit paths may be given:

```sh
python3 main.py <input.in> <output.out>
```

The answer is written as `{"ranked": ["g123", ...]}`.

# Model: skill ratings + tournament simulator

Status 2026-11-28: v1 (round-level Gaussian simulator). Reproduce:

```bash
python -m scripts.tune_skill                 # optional: retune rating parameters on 2012-2020
python -m scripts.build_snapshots            # hourly causal player states (2016+)
SIM_TAG=v1 python -m scripts.eval_sim 2016 2026
```

## 1. Skill ratings (`pgasim/models/skill.py`)

Strokes gained per round against the average PGA Tour player active in the past year, computed
causally: events in date order; each round's difficulty is estimated from that round's scores
plus the players' **pre-event** ratings; the round's strokes gained are then added to each
player's history. A player's rating is an exponentially time-decayed mean of his strokes gained,
shrunk to a prior, with the effective sample capped.

| Parameter | Value | Meaning |
|---|---|---|
| `tau_days` | 590 | e-folding time of old rounds |
| `k0` | 3.5 | prior strength in rounds |
| `prior_new` | -1.18 | prior for a player with no history (debutants are weak) |
| `weight_cap` | 41.7 | effective rounds are capped here (keeps ratings responsive) |

Tuned on 2012-2020 by squared error of next-round strokes gained. Out of sample (2021-2024):
RMSE 2.826 strokes against a raw SD of 2.97. A player-specific variance is **not** used: the
residual SD of a player in one season barely predicts the next (correlation 0.03).

Known gaps: course per player-round on multi-course events; LIV players have no PGA Tour rounds
after 2022, so their ratings are stale at majors; no strokes-gained categories or course fit.

## 2. Simulator (`pgasim/models/sim.py`)

From any snapshot: each alive player's remaining strokes ~ Normal(h x mu_i, h x 2.8^2 / 18) over
his remaining h holes, where mu_i = course scoring of an average player per hole (estimated from
this event's holes so far, shrunk to par) - skill_i / 18. Skill is the pre-event rating updated
with this week's strokes gained (as holes / 18 rounds of evidence) and drawn per simulation from
its posterior. Totals are rounded to whole strokes; the cut (top N and ties, rule by event and
season) is applied when it has not yet been made; tied leaders go to a random playoff.

Win probabilities use **conditional Monte Carlo**: in each simulation a player's own last stage
is integrated analytically against the best score of the others, so longshots get smooth,
non-zero probabilities (plain counting with 2,000 sims gave many exact zeros, which the log-loss
floor punishes hard).

Simulated books have realistic tie structure: top 5 pays 5.8 players on average (ESPN 6.0),
top 10 11.5 (11.6), cut ~72.

Not yet modelled: hole-by-hole scoring distributions, wave / weather correlation, withdrawals,
front / back nine difficulty.

## 3. Results (time-averaged winner log loss, hourly snapshots during play, each event equal)

All events with tee times:

| Seasons | Events | B0 leaderboard | B1 pre-tournament only | Simulator |
|---|---|---|---|---|
| 2016-2023 | 356 | 2.974 | 3.86 | **2.63** |
| 2024-2026 | 131 | 2.947 | 4.13 | **2.76** |

Against Kalshi on **identical snapshots** (Kalshi winner mids, power de-vigged; only events where
the winner's market was matched):

| Season | Events | B0 | Simulator v1 | Market | Market sharpened (k = 1.13, fit on 2025) |
|---|---|---|---|---|---|
| 2025 | 33 | 2.945 | **2.555** | 2.655 | 2.641 |
| 2026 | 39 | 2.960 | 2.661 | **2.649** | 2.637 |

**Blend** (geometric: market^(1-w) x simulator^w, renormalised), w fitted on 2025 = 0.68, scored
once on 2026: **2.577**, a gain of **0.072 nats over the market** (95 % CI over events 0.021 to
0.129; better in 64 % of events) and 0.061 over the sharpened-market placebo (CI -0.008 to
0.142). Caveat: the 2026 numbers for a few blend weights were looked at before w was fitted on
2025; the fitted w was not chosen from them.

Where each wins (2026, winner's log loss by holes completed): the market is better before the
event and in round 1 (pre-tournament 3.86 vs 4.06), the simulator is better in rounds 3-4
(54-72 holes: 1.20 vs 1.35). The market's pre-tournament skill information is better than these
ratings; the simulator converts in-play scores into probabilities better than the market.

### Is the in-play advantage a timing leak?

ESPN gives no per-hole times, so hole completion times are estimated from tee times (section 6 of
the brief). If the estimates ran early, the simulator would "see" holes before the market could.
Checks:

* **Lead-lag of hourly changes** (players with p > 2 %, 20,804 hour pairs): correlation of the
  market's change with the simulator's change in the **same** hour 0.61, the simulator's
  **previous** hour 0.04, its **next** hour 0.12. Market moves do not trail the simulator, so the
  estimated times are not early; if anything they are slightly late (conservative).
* **Stale simulator:** with the simulator's state one hour old, the blend still scores 2.624 vs
  the market's 2.640 on 2026; two hours old, 2.641 vs 2.614.

Neither check is proof. The clean test is forward: live recordings of ESPN and Kalshi together.

## 4. Next steps

1. **Pre-tournament skill** is where the market is ahead (0.2 nats before R1): recency /
   form weighting, course history and course fit, strokes-gained categories (not in ESPN), LIV
   players' ratings at majors, field-strength checks.
2. **Hole-by-hole simulator** with wave / weather shocks (wave effects SD ~0.85 strokes per round,
   `docs/MARKET_AUDIT.md` section 6) and par-3/4/5 scoring distributions; needed for top-N ties,
   round-leader and matchup markets.
3. Price top-N / make-cut / matchups from the same simulations and compare with those books.
4. Then phase 3: port the F1 trading backtester; pre-registered strategy round on 2026 with the
   blend as the signal; placebos (market on itself, sharpened market, stale model).

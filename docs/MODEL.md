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

**v2 additions (all tours + world ranking):**

* **Rounds from every tour ESPN covers:** DP World Tour (253k rounds, 2010+), Korn Ferry Tour
  (194k, 2010+, with holes) and LIV (10k, 2022+, round scores only) are pooled with the PGA Tour
  (302k). ESPN player ids are shared across tours. The round-difficulty step links the tours'
  scales through players who play several tours; the anchor (rating 0) is the average active
  player who has played on the PGA Tour. Out-of-sample error on PGA Tour rounds 2021-2024:
  2.826 -> **2.812**.
* **Debutant prior by tour** of the player's first round.
* **World ranking (OWGR) as the prior:** a player's rating shrinks towards
  a + b x log(OWGR points average + 0.02), taken from the week before the event, instead of a flat
  prior. OWGR history comes from owgr.com's public JSON (`scripts/fetch_owgr.py`), matched by name
  for 2,152 of 2,470 PGA Tour players since 2014. Effect (2021-2024, out of sample, OWGR added
  post hoc): players with 0-10 rounds of history 3.561 -> 3.457, 10-50 rounds 3.088 -> 3.072,
  50+ rounds 2.779 -> 2.775. As expected, rankings help where results are scarce and add almost
  nothing for established players, whose results already contain the information.

Known gaps: course per player-round on multi-course events; no strokes-gained categories or
course fit.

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

**Waves and today's conditions (v2, tested on 2019-2021):** a shared random shock per (round,
wave) (SD 0.6 strokes per round), where the wave split is known at the time (R1-R2 from the
start, later rounds 14 h before their first tee time), and the remaining holes of the round in
progress use the scoring rate observed so far in that round and wave (shrunk, 150 holes). Winner
log loss: 2.610 (v1) / 2.611 (waves) / 2.608 (conditions) / 2.609 (both). **Waves do not move
winner probabilities**: contenders mostly share waves, and the cut absorbs most of the draw. They
matter for cut, round-leader and matchup markets, which use the hole simulator below.

Not yet modelled in the winner simulator: hole-by-hole distributions, withdrawals.

## 2b. Hole-level model (`pgasim/models/holes.py`) and round leaders (`pgasim/models/roundsim.py`)

Per hole, the score (-2 .. +3 vs par) is drawn from an empirical table by par and the player's
expected score m = field mean on the hole + slope[par] x (skill - field skill). Skill matters
more on long holes: 0.042 / 0.056 / 0.071 strokes per hole per stroke of round skill for par 3 /
4 / 5 (sum over a round = 1.00, the rating scale). Holes are close to independent within a round:
per-hole SDs 0.61 / 0.65 / 0.73 add to a round SD of 2.80. Out-of-sample calibration (fitted
2016-2021, tested 2022-2023): predicted eagle / birdie / par / bogey / double+ rates within about
0.5 percentage points of actual for each par.

The round simulator plays every remaining hole to the end of a target round, with conditions per
(round, wave, par) estimated from the field's completed holes and a shared wave shock, and pays
tied leaders 1/N (Kalshi's round-leader rule). Pre-round log loss of the actual leader
(2023 only so far): R1 4.63 (uniform 4.77), R2 2.52 (4.76), R3 1.72 (4.24). The round-1 leader
is close to a lottery before play starts.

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

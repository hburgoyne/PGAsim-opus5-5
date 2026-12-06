# Model: skill ratings + tournament simulator

Status 2026-11-28: winner simulator v2 (round-level, all-tour + OWGR ratings) and a hole-by-hole
round simulator for round-leader markets. Reproduce:

```bash
python -m scripts.tune_skill                 # optional: retune rating parameters on 2012-2020
python -m scripts.build_snapshots            # hourly causal player states (2016+)
python -m scripts.eval_sim 2016 2026         # current (v2) settings are the defaults
python -m scripts.compare_market v2          # needs market_panel_1h from scripts.audit_markets
```

The full rebuild order, including the ratings table, is in docs/ARCHITECTURE.md. Sections 1-3
describe how the model was built up (v0 -> v1 -> v2); the tables in section 3 for v0/v1 are
historical and are not what the current code produces.

## 1. Skill ratings (`pgasim/models/skill.py`)

Strokes gained per round against the average PGA Tour player active in the past year, computed
causally: events in date order; each round's difficulty is estimated from that round's scores
plus the players' **pre-event** ratings; the round's strokes gained are then added to each
player's history. A player's rating is an exponentially time-decayed mean of his strokes gained,
shrunk to a prior, with the effective sample capped.

Current parameters (`SkillParams` defaults, v2; tuned on 2012-2020 by squared error of PGA Tour
next-round strokes gained, with ratings built from all four tours):

| Parameter | Value | Meaning |
|---|---|---|
| `tau_days` | 417 | e-folding time of old rounds |
| `k0` | 1.03 | prior strength in rounds |
| `weight_cap` | 46.8 | effective rounds are capped here (keeps ratings responsive) |
| `prior_by_tour` | PGA -1.96, DP World -1.38, Korn Ferry -1.13, LIV 0.00 | prior for a player with no history, by the tour of his first round |
| `owgr_a`, `owgr_b` | -0.339, 0.227 | prior = a + b x log(OWGR points avg + 0.02) where the player has an OWGR record |
| `prior_new` | -1.18 | fallback prior when nothing else applies |
| `sd_round` | 2.8 | round-to-round SD used by the simulators |

Out of sample (PGA Tour rounds 2021-2024): RMSE **2.804** strokes against a raw SD of 2.97
(v1, PGA Tour only, flat prior: 2.826; parameters then were tau 590, k0 3.5, prior -1.18, cap 41.7). A player-specific variance is **not** used: the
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
(2023): R1 4.63 (uniform 4.77), R2 2.52 (4.76), R3 1.72 (4.24); 2026 in 3c. The round-1 leader
is close to a lottery before play starts.

## 3. Results (time-averaged winner log loss, hourly snapshots during play, each event equal)

**Historical (v1 simulator, run of 2026-11-28, before the T1 hole timing).** The v1 simulator is
superseded and was not re-run on 2026-12-05; current figures are in 3b (winner) and 3c (round
leaders). The tables and the timing checks below are kept for the record; the 2026-12-05 re-run
moved the 2026 market comparison materially (3b), so read them as pre-T1.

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

## 3b. v2 results (all-tour + OWGR ratings, today's conditions)

`python -m scripts.eval_sim 2016 2026`, then `python -m scripts.compare_market v2` (blend
weight and sharpening fitted on 2025, 2026 scored once). Re-run 2026-12-05 after the T1 hole
timing (docs/PREREGISTRATION.md T1), the rebuilt tables and the rebuilt market panel (H2c rule 5,
event mapping). H3 keeps its registered w = 0.698, k = 1.133.

| | 2016-2023 (356) | 2024-2026 (131) | Kalshi 2025 (34) | Kalshi 2026 (39) |
|---|---|---|---|---|
| B0 leaderboard | 2.983 | 2.949 | 2.943 | 3.009 |
| B1 pre-tournament only | 3.852 | 4.035 | | |
| Simulator v2 | 2.639 | **2.690** | 2.565 | 2.709 |
| Market / sharpened (k = 1.125) | | | 2.640 / 2.629 | 2.592 / 2.581 |
| Blend v2 (w = 0.636) | | | 2.456 | **2.580** |

v2 blend vs market on 2026: **+0.013 (CI -0.030 .. +0.061)**, better in 46 % of events; vs the
sharpened market +0.001 (CI -0.057 .. +0.070); the simulator alone is 0.117 nats worse than the
market (CI -0.189 .. -0.038). Without the snapshot hours of T1 suspect rounds: blend vs market
+0.015 (CI -0.021 .. +0.052), vs sharpened +0.005 (CI -0.045 .. +0.057). **What changed:**
before the re-run (2026-11-28) the blend gained +0.069 over the market (CI +0.016 .. +0.128) and
+0.060 over the sharpened placebo; the 2026 market now scores 2.592 instead of 2.659 (rebuilt
panel, whose changes are: no-ask leaders priced at (bid + 1) / 2, causal > 100-contract universe, the 2026 Open and
PGA Championship mapped) and the simulator 2.709 instead of 2.666 (holes seen later under T1).
The winner blend no longer beats the market. Simulator-only scores barely move (2016-2023 2.639
both times; `PGASIM_TIMING=median3`: 2.635 / 2.685). The better ratings help most for weak and
new players and so move winner probabilities little. **The market keeps a ~0.15-nat
edge before the event** (2026: 3.86 vs 4.02; 2026-11-28 run, pre-event snapshots, not re-run); our pre-tournament probabilities are well
calibrated (best sharpening exponent 1.08, gain 0.0035), so the gap is information (likely
strokes-gained categories, course fit, news), not calibration. Tuning the ratings directly on
pre-tournament winner log loss gained only 0.006 nats (round SD 2.61 instead of 2.8; not adopted
yet).

## 3c. Round-leader markets: the first signal that passes the log-loss gate

`python -m scripts.eval_round_leader 2026 2026 hourly` then
`python -m scripts.compare_round_leader`. Hourly snapshots during each round (and 1 h before it),
Kalshi round-leader mids power-de-vigged, dead-heat cross-entropy per (event, round) averaged
over snapshots. Blend weight and the sharpening exponent are fitted on events before 2026-07-01
and scored on the rest (split fixed before the first run). Tournaments are mapped through the
winner market's code (an earlier date-based mapping matched some round-1 markets to the previous
week's event; fixed before these results).

Re-run 2026-12-05 with the T1 hole timing (which `eval_round_leader` now uses for its conditions
too) and the H2c panel rule 5:

| Period | Event-rounds | Market | Sharpened (k = 1.244) | Hole simulator | Blend (w = 0.183) |
|---|---|---|---|---|---|
| Jan-Jun 2026 (fit) | 40 | 1.814 | 1.776 | 1.964 | **1.764** |
| Jul-Nov 2026 (test) | 45 | 2.031 | 2.028 | 2.254 | **1.976** |

Test, by round: R1 leader 2.835 / 3.196 / **2.799** (market / sim / blend, 15 event-rounds),
R2 1.798 / 2.064 / **1.739** (16), R3 1.438 / 1.463 / **1.365** (14).
**Blend vs sharpened market on the test half: +0.052 nats (95 % CI +0.010 .. +0.095), better in
58 % of event-rounds**; vs the raw market +0.055 (CI +0.040 .. +0.072). Fit half: +0.012 vs the
sharpened market (CI -0.045 .. +0.075). Suspect rounds excluded (T1): fit 34 event-rounds, +0.034
vs sharpened (CI -0.027 .. +0.102); the test half keeps all 45 (its 2 suspect rounds are not in
the panel). `PGASIM_TIMING=median3`: w = 0.249, test +0.053 vs sharpened (CI +0.005 .. +0.102).

**What changed and why** (correction under registration T1): before the re-run the test gain was
+0.078 (CI +0.027 .. +0.138) with w = 0.62 fitted on 49 fit-half event-rounds; under the later
(T1) hole times the simulator alone is worse than the market overall in both halves (fit 1.964
vs 1.814; test 2.254 vs 2.031, every round) and the refitted weight on it falls to **0.183**. That weight is exploratory: the registered H2 / H2c backtests
and the live engine keep **w = 0.623, k = 1.21** (docs/PREREGISTRATION.md), and with them the
H2c re-score lost money on both halves (section 4). The 2026 test half is spent (amendment (b)),
so the refitted weight cannot be tested on it.

Pre-round log loss of the actual leader, 2026 (`eval_round_leader 2026 2026 hourly`): R1 4.647
(uniform 4.691), R2 2.995 (4.689), R3 1.613 (4.29).

Timing check (pre-T1 run of 2026-11-28, not re-run; lead-lag of hourly logit changes, players with p > 2 %): market change vs
simulator change in the same hour 0.585, previous hour -0.002, next hour 0.246. The market leads
the simulator slightly, so the estimated hole times are not early and there is no sign of
look-ahead.

These markets are large (round-1 leader 346M contracts in 2026, round 2 89M, round 3 51M) and
appear less efficient than the winner market. Caveats: one season, 45 test event-rounds, hourly
closes (no order book), no fees or execution yet. This is the candidate for the first
pre-registered strategy round.

## 4. Next steps

1. **Phase 3: done.** Round-leader trading (H2) narrowly failed when first scored (test half
   +1.4 % per event-round at $1,000, CI -1.2 .. +4.1 %). Re-scored with the corrected execution
   and hole timing (H2c, 2026-12-05) it **failed outright**: test -2.07 % per event-round at
   $1,000 (CI -4.33 .. +0.25 %), -0.67 % at $10,000 (CI -3.12 .. +1.82 %), below the
   market-only placebos; the same with suspect rounds excluded. Winner trading failed in both
   versions (H3c: hold -3.31 %, take profit -4.08 % per event, both CIs below 0). The 2026 season
   replay of the live engine (`scripts.build_season`, exploratory) ends at 0.59x (fit 0.95x, test
   0.62x); fixed $1,000 per round, test half G -1.02 %. Season bankroll simulation:
   `scripts/season_montecarlo.py`.
2. **Phase 4: live desk built** (docs/LIVE.md). Next: the H2b forward test on live recordings,
   from the Hero World Challenge (2026-12-03), with real hole timing and order books.
3. **Re-run the market comparisons and H2/H3 with `pgasim/names.py` matching**
   (docs/KNOWN_ISSUES.md #1).
4. **Pre-tournament skill** is still where the market is ahead for winners (~0.15 nats): course
   history and fit, form, and the information that strokes-gained categories carry.
5. Price top-N / make-cut / head-to-heads / 3-balls with the hole simulator and compare with
   those books (the same machinery as round leaders).

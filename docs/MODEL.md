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
expected score m = field mean on the hole + slope[par] x (field skill - skill) (ratings are
strokes gained: better players have a lower m). Skill matters more on long holes: 0.042 / 0.056 /
0.071 strokes per hole per stroke of round skill for par 3 / 4 / 5 (sum over a round = 1.00, the
rating scale). Each table bin sits at its realised mean score, so E[score | m] = m
(`python -m scripts.fit_hole_tables` prints d E[score] / d m = 0.998 / 0.999 / 1.002) and a
4-stroke rating gap simulates to a ~4-stroke round gap (`tests/test_models_money.py` asserts
4 +- 0.15). In the round simulator a player's expectation is
cond - slope x skill, with cond a skill-0 player's expected score per (round, wave, par) and the
tour prior per hole 0.115 / 0.110 / -0.260 for a skill-0 player (2016-2023).

**Corrected 2026-11-28 (code review):** the tables used to be fitted with the skill term's sign
reversed (a better player got a worse m, so only part of a rating gap reached the simulated round
in the review's checks; `fit_hole_tables` printed d E[score] / d m of 0.83-0.87 with the sign fixed
but bins at mean predicted m), and the simulator added slope x field
skill on top of a skill-0 cond (about +1 stroke per round for everyone with holes left relative to
players in the clubhouse). Results in 3c are from the corrected model.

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

## 3b. v2 results (all-tour + OWGR ratings, today's conditions)

`python -m scripts.eval_sim 2016 2026`, then `python -m scripts.compare_market v2` (blend
weight and sharpening fitted on 2025; 2026 was scored once before the review). Re-run 2026-11-28 after the code review:
the 2025-26 Masters, U.S. Open and The Open (and 2020 RSM, 2021 Safeway) are back in the snapshots
(a tee-time filter dropped them), The Open and the 2026 PGA Championship are matched to their
Kalshi books, duplicate Kalshi listings no longer remove players, holes scored triple bogey or
worse are kept, the corrupt 2019 RBC Canadian Open is excluded, a winner event counts only if
its winner is quoted while a market exists, and a bid with no ask ($1) is a usable quote (it was
masked, carrying an older, much lower mid forward when a player had all but won). Earlier runs: w = 0.698, k = 1.133 (used by H3),
2026 blend 2.579 vs market 2.649 on 39 events.

| | 2016-2023 (357) | 2024-2026 (137) | Kalshi 2025 (37) | Kalshi 2026 (43) |
|---|---|---|---|---|
| B0 leaderboard | 2.976 | 2.921 | 2.878 | 2.954 |
| B1 pre-tournament only | 3.864 | 4.014 | | |
| Simulator v2 | 2.639 | **2.662** | 2.474 | 2.706 |
| Market / sharpened (k = 1.15) | | | 2.606 / 2.587 | 2.712 / 2.714 |
| Blend v2 (w = 0.71) | | | 2.389 | **2.639** |

v2 blend vs market on 2026: +0.074 (CI +0.023 .. +0.130, better in 63 % of events); vs the
sharpened market +0.075 (CI -0.000 .. +0.157), still not significant against the placebo; the
simulator alone vs the market +0.006 (CI -0.070 .. +0.090). These 2026 numbers re-score a season
already scored before the review (exploratory). (The v1 row of earlier versions of
this table was scored on older snapshots and is dropped: on identical 2025-26 snapshots v1 and v2
differ by about 0.01.) The better ratings help most for weak and new players and so move winner
probabilities little. **The market keeps a ~0.15-nat edge before the event** (measured before the
review: 2026 3.86 vs 4.02; not re-run); our pre-tournament probabilities are well calibrated
(best sharpening exponent 1.08, gain 0.0035), so the gap is information (likely strokes-gained
categories, course fit, news), not calibration. Tuning the ratings directly on pre-tournament
winner log loss gained only 0.006 nats (round SD 2.61 instead of 2.8; not adopted yet; see
KNOWN_ISSUES #11 on why 2.8 slightly double-counts rating error).

## 3c. Round-leader markets: the first signal that passes the log-loss gate

`python -m scripts.eval_round_leader 2026 2026 hourly` then
`python -m scripts.compare_round_leader`. Hourly snapshots during each round (and 1 h before it),
Kalshi round-leader mids power-de-vigged, dead-heat cross-entropy per (event, round) averaged
over snapshots. Blend weight and the sharpening exponent are fitted on events before 2026-07-01
and scored on the rest (split fixed before the first run). Tournaments are mapped through the
winner market's code (an earlier date-based mapping matched some round-1 markets to the previous
week's event; fixed before these results).

Re-run 2026-11-28 after the code review with the corrected hole model (section 2b), The Open
and four more events matched, holes scored triple bogey or worse kept, snapshots with no usable
market dropped (they were scored as a uniform floor), bid-only quotes kept (they were masked and
an older mid carried forward, which made the market look worse exactly when it knew the leader),
and NaN-safe leader labels. **The test half had already been scored, so these numbers are
exploratory**, not a new out-of-sample result. The blend weight and sharpening refitted on the
fit half are w = 0.569, k = 1.205 (H2 keeps its registered 0.623 / 1.21):

| Period | Event-rounds | Market | Sharpened (k = 1.21) | Hole simulator | Blend (w = 0.57) |
|---|---|---|---|---|---|
| Jan-Jun 2026 (fit) | 53 | 1.876 | 1.844 | 1.837 | **1.753** |
| Jul-Nov 2026 (test) | 48 | 2.143 | 2.142 | 2.165 | **2.060** |

Test, by round: R1 leader 3.022 / 3.067 / **2.955** (market / sim / blend, 16 event-rounds),
R2 1.884 / 1.945 / **1.815** (17), R3 1.500 / 1.453 / **1.385** (15).
Blend vs sharpened market on the test half: +0.082 nats (95 % CI +0.035 .. +0.135), better in
65 % of event-rounds; vs the raw market +0.083 (CI +0.046 .. +0.123). (The registered-era first
result, before the review: **+0.078, CI +0.027 .. +0.138**, 45 event-rounds; its fit-half
"simulator best" result was an artefact of snapshots with no market.)

**Robustness (exploratory, same script):**
* Without snapshots where the estimated state has the round already finished (2.2 % of rows):
  +0.080 (CI +0.033 .. +0.134). The end-of-round look-ahead does not drive the log-loss result.
* With the simulator one hour stale **and the blend weight kept at the fresh fit (0.57)**: -0.008
  (CI -0.060 .. +0.049). This overstates the decay: an hour-old simulator deserves a lower weight.
* **Hole times delayed, weight refitted** (`python -m scripts.check_hole_timing shift`: every
  estimated hole time delayed, the 2026 pipeline re-run, w and k refitted on the fit half):

  | Delay | Test gain vs sharpened | Fitted w | H2 backtest G, test (registered w = 0.623) |
  |---|---|---|---|
  | 0 min | +0.082 (+0.036 .. +0.132) | 0.57 | +1.51 % (-0.66 .. +4.09) |
  | 15 min | +0.068 (+0.024 .. +0.114) | 0.45 | -0.65 % (-2.88 .. +1.63) |
  | 30 min | +0.057 (+0.016 .. +0.099) | 0.35 | -1.28 % (-4.18 .. +1.73) |
  | 45 min | +0.053 (+0.015 .. +0.092) | 0.27 | -0.98 % (-3.62 .. +1.84) |
  | 60 min | +0.042 (+0.003 .. +0.083) | 0.24 | -0.67 % (-3.55 .. +2.28) |

  The log-loss gain decays gradually and is still positive with the information an hour late, so
  it is not mainly look-ahead. The trading result is fragile: with the registered weight it is
  gone after a 15-minute delay.
* **Market reaction to big holes** (`python -m scripts.check_hole_timing reaction`; 282 eagles or
  doubles of players priced 3-97c in winner markets, 77 events): the signed logit change is +0.72
  in the hourly candle containing the estimated hole time, +0.11 in the next, +0.07 in the one
  after, about 0 in the hours before. Estimates in the first third of an hour show no spill into
  the next candle, those in the last third about 40 %: estimate error plus market reaction time
  is of the order of 10-20 minutes, not an hour, and does not grow through the round (holes 13-18
  spill 18 %). Round-leader markets (55 holes) look the same with wide intervals.
* One example of a possible early estimate: Mexico Open 2026 R1, the simulator put Karl Vilips at
  15 % at 20:00 UTC while the Kalshi quote stayed at 1-2c with no trades until 22:00, then 95c at
  23:00. Individual estimates can be far off (delays, end of round: KNOWN_ISSUES #5).

**Reading.** The model carries real information beyond the market (it survives an hour's delay in
log loss), but most of the *tradable* edge after fees sits in the first ~15 minutes, the same
order as the timing uncertainty of the historical data. Whether the engine is fast enough live
(ESPN polled every minute, itself behind the course) is what H2b measures.

Timing check before the review (lead-lag of hourly logit changes, players with p > 2 %): market
change vs simulator change in the same hour 0.585, previous hour -0.002, next hour 0.246. That
check cannot separate the two explanations either.

These markets are large (round-1 leader 346M contracts in 2026, round 2 89M, round 3 51M) and
appear less efficient than the winner market. Caveats: one season, 45 test event-rounds, hourly
closes (no order book), no fees or execution yet. This is the candidate for the first
pre-registered strategy round.

## 4. Next steps

1. **Phase 3: done.** Round-leader trading (H2) narrowly failed: test half +1.4 % per
   event-round at $1,000 (CI -1.2 .. +4.1 %), +1.9 % at $10,000 (CI -0.5 .. +4.4 %); every
   market-only placebo negative. Winner trading (H3 / H3b) failed; taking profit early did not
   help. After the 2026-11-28 review fixes (exploratory re-run): test +1.51 % (CI -0.65 ..
   +3.97 %), and the edge vanishes with a one-hour-stale simulator (3c). The live engine's replay
   of 2026 (after the fixes; `python -m scripts.build_playback summary`): round leaders, test half
   +0.93 % per round (CI -1.3 .. +3.5 %, 53 event-rounds); fit half +2.6 % (57). Season bankroll simulation: `scripts/season_montecarlo.py`.
2. **Phase 4: live desk built** (docs/LIVE.md). Next: the H2b forward test on live recordings,
   from the Hero World Challenge (2026-12-03), with real hole timing and order books.
3. **Re-run the market comparisons and H2/H3 with `pgasim/names.py` matching**
   (docs/KNOWN_ISSUES.md #1).
4. **Separate a speed edge from hole-time look-ahead** before trusting any round-leader P&L:
   H2b on live recordings, and in the meantime a lead-lag check on the last two hours of each
   round and a "latest plausible" `hole_times` variant (KNOWN_ISSUES #5).
5. **Pre-tournament skill** is still where the market is ahead for winners (~0.15 nats): course
   history and fit, form, and the information that strokes-gained categories carry.
6. Price top-N / make-cut / head-to-heads / 3-balls with the hole simulator and compare with
   those books (the same machinery as round leaders).

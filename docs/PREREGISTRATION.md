# Pre-registered tests

Each entry is written down **before** the test data is looked at. Results are appended below the
entry and the entry itself is never edited afterwards (git history is the record).

## Summary (status 2026-11-29)

| Id | Hypothesis | Data | Result |
|---|---|---|---|
| H1 | Top-5 / top-10 books under-priced before R1 (buy every contract at the ask) | 10 discovery + 33 test tournaments, 2026 | **Failed** (-34 % / -26 % on test) |
| H1b | H1 rule, forward | events after 2026-11-28 | pending (needs live recordings) |
| H2 | Trade round-leader markets with the model blend | fit Jan-Jun 2026, test Jul-Nov 2026 (45 event-rounds) | **Failed narrowly** (+1.4 % per round at $1k, CI -1.2 .. +4.1 %) |
| H2b | H2 rules, forward, on live recordings | from 2026-12-01, evaluated after 60 event-rounds | pending |
| H3 / H3b | Trade winner markets with the blend; hold vs take profit | fit 2025, test 2026 (39 events) | **Failed** (+2.9 % / +1.5 % per event on the current panel, CIs include 0; first scored +1.7 % / +1.4 %, see H3 correction) |
| H4 / H4m | Buy NO only (blend; de-vigged market as a model-free longshot fade) | live recordings from 2026-12-01, round leaders after 60 event-rounds, winners after 20 events | pending |
| H5 | Winner markets, buy YES only with the blend | live recordings from 2026-12-01, evaluated after 40 events | pending |
| H2c | H2 re-scored with the corrected execution and universe (and T1 timing) | as H2 (45 test event-rounds) | **Failed** (re-scored 2026-12-05: -2.07 % per round at $1k, CI -4.33 .. +0.25 %; below every market-only placebo; same with suspect rounds excluded) |
| H3c | H3 / H3b re-scored with the corrected execution and universe (and T1 timing) | as H3 (39 test events) | **Failed** (re-scored 2026-12-05: hold -3.31 %, take profit -4.08 % per event, both CIs below 0; same with suspect rounds excluded) |
| T1 | Hole-timing correction (model-only re-scores) | 2016-2026 | Corrections reported 2026-12-05: round-leader blend vs sharpened market +0.052 nats on the test half (CI +0.010 .. +0.095); winner blend vs sharpened +0.001 (CI -0.057 .. +0.070) |

Fixed values the live engine uses from these registrations: round-leader blend weight 0.623 and
sharpening 1.21 (H2); winner blend weight 0.698 and sharpening 1.133 (H3); edge 1c after fees,
0.25 Kelly, 50 % max deployed, next-hour fills capped at 25 % of volume.

## H1: Top-N books are under-priced before round 1 (registered 2026-11-28)

**Discovery** (phase-0 audit, 10 tournaments whose top-N candles were fetched first:
AUCPBCS26, BAC26, BAOUC26, BICA26, BMC26, BUBC26, THRC26, TOC26, VIMO26, WOWTC26). Kalshi top-N
markets pay every tied player in full, so a fair top-5 book pays ~6.0 contracts, top-10 ~11.6.
Before R1 the books' mids summed to ~4.4 (top 5) and ~9.9 (top 10). Buying one contract of every
market at the ask 1 h before R1 returned +1.13 (top 5) and +0.93 (top 10) contracts per book
before fees; top 20 and later snapshots were negative.

**Rule (fixed now):**
* Snapshot: 1 h before the first round-1 tee time (ESPN), using the last hourly candle at or
  before it.
* For each of `KXPGATOP5` and `KXPGATOP10` separately: buy 1 contract of every market of the
  event whose yes ask at the snapshot is below $1 (no other filter). Hold to settlement.
* P&L per book = contracts that settle yes - sum of asks - fees, with Kalshi's quadratic taker
  fee 0.07 x C x P x (1 - P) rounded up to the cent per order, computed for orders of C = 100
  contracts and reported per contract.
* Unit: one event (tournament). Report the mean per event, a bootstrap 95 % CI over events, and
  each season separately.

**Test set:** every 2026 tournament with top-N candles **not** in the discovery list.

**Pass:** mean net P&L per book > 0 with the bootstrap CI excluding 0, for top 5 or top 10, and
not driven by one event (profit still > 0 after removing the best event).

**Known limits:** hourly-close asks may not have been fillable in size (no order-book history);
this is a test of mispricing, not yet of capacity. Capacity and live fills are checked from live
order-book recordings before any money is used.

### H1 result (2026-11-28): **FAILED**

`python -m scripts.test_h1_topn`, test set = 33 tournaments of 2026 not in the discovery list:

| Book | Set | Events | Mean cost | Mean payout | Fees | Net per book | 95 % CI | Return |
|---|---|---|---|---|---|---|---|---|
| Top 5 | discovery | 10 | 5.17 | 6.30 | 0.31 | +0.82 | +0.08 .. +1.68 | +15.8 % |
| Top 5 | **test** | 33 | 8.18 | 5.79 | 0.39 | **-2.78** | -6.11 .. -0.73 | -33.9 % |
| Top 10 | discovery | 10 | 10.72 | 11.50 | 0.59 | +0.19 | -0.82 .. +1.13 | +1.7 % |
| Top 10 | **test** | 33 | 14.13 | 11.18 | 0.66 | **-3.62** | -7.10 .. -1.19 | -25.6 % |

## H1b: forward test of H1 on events not yet played (registered 2026-11-28)

Descriptive only, not a finding: the top-5 book's cost fell through 2026 and was below its payout
from July on. Low prior. Same rule as H1, applied to every PGA Tour event that starts after
2026-11-28, using prices recorded live (order book, not hourly candles) so fills can be checked.
Evaluated once 20 events have been recorded; same pass criteria as H1.

## H2: Trading Kalshi round-leader markets with the model blend (registered 2026-11-28)

Registered after the log-loss gate (docs/MODEL.md section 3c) and **before any P&L was
computed**. All knobs are fixed here from the F1 protocol or from the fit half; none is chosen by
P&L.

**Data.** Kalshi `KXPGAR1LEAD`, `KXPGAR2LEAD`, `KXPGAR3LEAD`, 2026, hourly candles. Snapshots
and players as in `scripts/compare_round_leader.py`. Fit half = event-rounds of events starting
before 2026-07-01; **test half = events from 2026-07-01** (45 event-rounds in the log-loss test).

**Signal.** Blend = power-de-vigged mid^(1 - w) x hole-simulator^w, renormalised over alive
players, w = 0.623 (fitted on the fit half by log loss).

**Decisions** at each hourly snapshot t during the round (and 1 h before it), on the hour-t
candle close quotes, for each player market with a quote:
* Buy YES at the ask if p - ask - fee(ask) >= 0.01; buy NO at 1 - bid if
  (1 - p) - (1 - bid) - fee(1 - bid) >= 0.01. fee(P) = Kalshi's quadratic taker fee
  0.07 x C x P x (1 - P), rounded up to the cent per order.
* Size: 0.25 x the multi-outcome Kelly position (maximising expected log wealth over "which
  player leads", given current holdings), positions only on markets passing the edge test, total
  cost of open positions at most 50 % of the event-round bankroll. Orders are for the difference
  between target and held contracts (no fractional contracts).
* Exit: sell a held YES at the bid if p < bid - fee(bid) - 0.01 (edge flipped); same for NO.
  Otherwise hold to settlement (tied leaders: YES pays 1/N rounded down to the cent).

**Execution.** Each order is a limit at the hour-t quote. It fills only if the next hour's candle
trades through it (ask low <= limit for buys, bid high >= limit for sells), at the limit, for at
most 25 % of that market's volume in that next hour. Taker fee charged on every fill. No order
can use information after t.

**Bankroll.** $1,000 fresh per event-round (also reported at $10,000 for capacity).

**Metric.** G = mean over event-rounds of ln(1 + R), R = event-round return on the bankroll.
Bootstrap 95 % CI over event-rounds. Reported for the fit half and the test half; the test half
is the decision.

**Placebos** (same rules, different signal): (a) the market itself (power-de-vigged mid; must be
<= ~0), (b) the sharpened market p^k, k = 1.21 (fitted on the fit half), (c) the blend with the
simulator one hour stale, (d) the simulator alone.

**Pass (test half):** G > 0 with the bootstrap lower bound > 0; G above every placebo; still
positive after dropping the best event-round; the ledger reconciles (cash + settled payouts =
final bankroll, to the cent).

### H2 result (2026-11-28): **FAILED (narrowly)**

`python -m scripts.backtest_round_leader 1000` and `... 10000`. One backtester bug was fixed
before these numbers: the Kelly optimiser was not scale invariant (at $10,000 it returned almost
no positions); it now solves in units of the Kelly sub-bankroll. No rule was changed. All books
reconcile (ledger sum = final cash, asserted per event-round).

G = mean ln(1 + R) per event-round, bootstrap 95 % CI:

| Half | Signal | G at $1,000 | 95 % CI | G at $10,000 | 95 % CI |
|---|---|---|---|---|---|
| fit | blend | +3.70 % | +0.53 .. +7.27 | +4.62 % | +1.92 .. +7.80 |
| fit | market (placebo a) | -1.78 % | | -0.43 % | |
| fit | sharpened (b) | -0.72 % | | +0.18 % | |
| fit | stale blend (c) | -1.38 % | | -1.05 % | |
| fit | simulator (d) | +4.87 % | | +5.16 % | |
| **test** | **blend** | **+1.39 %** | **-1.22 .. +4.06** | **+1.88 %** | **-0.51 .. +4.40** |
| test | market (a) | -1.30 % | -2.75 .. -0.20 | -0.35 % | |
| test | sharpened (b) | -1.09 % | | -0.27 % | |
| test | stale blend (c) | -0.86 % | | +0.76 % | |
| test | simulator (d) | +2.08 % | -2.83 .. +7.66 | +1.72 % | -2.36 .. +6.08 |

Test half, blend at $1,000: traded in 45 of 45 event-rounds, 9.4 fills and $216 staked per
round, fees $6.7; without the best event-round +0.66 %. At $10,000: $1,983 staked, fees $55.

Against the criteria: G > 0 yes, **lower bound > 0 no**; above the market, sharpened and stale
placebos yes, **above the simulator-alone signal no** (at $1,000; yes at $10,000); positive
without the best event-round yes; ledger reconciles yes. Verdict: not passed. The direction is
consistent (positive in both halves, every market-only placebo negative, the one-hour-stale
signal loses most of the edge), but 45 event-rounds cannot separate +1-2 % per round from zero.

## H2b: forward test of H2 on live recordings (registered 2026-11-28)

Same rules, signal and parameters as H2 (w = 0.623, k = 1.21), no refitting, applied to every
PGA Tour round-leader market from 2026-12-01 on, using live-recorded ESPN leaderboards and
Kalshi order books (fills checked against recorded depth, decisions within 5 minutes of a
scoring update instead of hourly). Evaluated after 60 event-rounds with the H2 pass criteria.

**Amendment (2026-12-04, during the first event, the 2026 Hero World Challenge).** The live
engine as first run decided on every one-minute frame and on every frame the round's markets were
quoted, from about 36 h before round 1. Round 1 produced 210 orders and 202 fills (H2 test half:
9.4 fills per round), about 40 of them edge-flip sells: the hole simulator is re-run each minute
and its sampling noise moved players back and forth across the 1c edge test, and each fill paid a
fee rounded up to the cent on small displayed sizes. That is not the rule H2 tested, and
"decisions within 5 minutes of a scoring update" was never backtested. **Amended to the H2 / H3
backtest schedule:** one decision per book per hour; round leaders only from 1 h before the
round's first tee time to 11 h after it (`scripts/eval_round_leader.py`); winner markets only while
a hole was completed in the last hour (`pgasim/data/snapshots.py`). Fills stay as registered
(displayed depth in the first recorded book after the decision). Edge, sizing, exits, fees and
signal are unchanged. The amendment was made after seeing that round's paper P&L (-5.1 %); it
restores the tested schedule rather than choosing among alternatives by P&L. H2b is scored by
replaying every recording with the amended engine (`pgasim.live`), including this event from its
start. The per-minute run's alerts and settled round are kept beside that recording as
`paper_state_per_minute_run.json` (git-ignored, like all of `data/live/`).

## H3 / H3b: trading Kalshi tournament-winner markets (registered 2026-11-28)

Registered before any winner-market P&L was computed. (The winner log-loss result, blend vs the
sharpened market +0.058 nats on 2026 with CI -0.011 .. +0.136, is known: this is a lower-prior
test than H2.)

**Data.** Kalshi winner markets (`KXPGATOUR` and the 2025 majors series), hourly candles, the
snapshots of `scripts/compare_market.py`. **Fit = 2025 events, test = 2026 events.**

**Signal.** Blend = power-de-vigged mid^(1 - w) x winner simulator v2^w, w = 0.698 (fitted on
2025 by log loss). Placebos: market itself, sharpened market (k = 1.133, fitted on 2025), the
blend with the simulator one hour stale, the simulator alone.

**Rules.** Identical to H2 (edge >= 1c after fees, 0.25 Kelly multi-outcome, at most 50 %
deployed, next-hour fills capped at 25 % of that hour's volume, taker fee on every fill, fresh
bankroll per **event**). Two exit policies, both reported:
* **H3 (hold):** sell only when the edge has flipped (p < bid - fee - 1c), as in H2.
* **H3b (take profit on convergence):** additionally sell a held YES as soon as the bid is at or
  above the model probability (bid >= p), and a held NO when 1 - ask >= 1 - p; the position can
  be re-entered later if the edge test passes again.

**Metric and pass criteria** as H2 (G per event, bootstrap CI over events, test half decides,
$1,000 and $10,000).

**Exploratory only (not a test):** the H3b exit applied to the H2 round-leader backtest; its test
half has already been seen for H2, so it is reported as descriptive.

### H3 / H3b result (2026-11-28): **FAILED**

`python -m scripts.backtest_winner 1000`. Test = 39 events of 2026, G per event:

| Exit | Signal | Fit 2025 (33) | Test 2026 (39) | Test 95 % CI | Test w/o best |
|---|---|---|---|---|---|
| hold (H3) | **blend** | +1.74 % | **+1.74 %** | -0.35 .. +4.32 | +0.92 % |
| hold | market itself | +1.27 % | +0.88 % | -0.22 .. +2.61 | +0.18 % |
| hold | sharpened | +1.49 % | +0.88 % | | |
| hold | stale blend | -2.14 % | -2.78 % | | |
| hold | simulator | +2.73 % | +1.20 % | | |
| take profit (H3b) | **blend** | +1.67 % | **+1.42 %** | -0.77 .. +3.88 | +0.58 % |
| take profit | market itself | +1.27 % | +0.91 % | | |

Neither passes (CI includes 0). Taking profit on convergence does not help (blend 5.6 sells per
event instead of 2.1, slightly lower G). Note the "market itself" placebo is not ~0 here: the
power de-vig shifts probability to favourites, and favourites are under-priced (MARKET_AUDIT
section 4), so trading the de-vigged market already harvests part of the favourite-longshot bias;
the blend's increment over it is about +0.9 % per event and not significant.

**Exploratory (round leaders, test half already seen for H2):** the take-profit exit gives test
G +1.33 % (CI -1.2 .. +3.9 %) vs +1.39 % holding: no difference.

**Exploratory (short-horizon reversal):** hourly changes in market logit have autocorrelation
-0.06 (winner) and -0.07 (round leader); after moves larger than 0.3 in logit, the next hour
gives back 7 % (winner) and 11 % (round leader) of the move, i.e. about 0.3c on a move from
10 % to 13 %, well below spread plus fees. Not tradable at hourly resolution.

## H4: buying NO only (registered 2026-11-29)

Registered **before** the exploratory side split below (H2/H3, `scripts.explore_side_split`) was
computed, and evaluated only on data recorded after this date. The H2 and H3 rules always allowed
NO purchases, but no test asked whether the NO side earns on its own. Motivation: the
favourite-longshot bias (MARKET_AUDIT section 4) means longshots are over-priced, and NO on an
over-priced player is the direct way to trade that.

**Data.** The live recordings of H2b (`data/live/`, from 2026-12-01): round-leader markets
(R1-R3) and tournament-winner markets, order books recorded every poll.

**Rules.** H2 rules exactly (edge >= 1c after fees, 0.25 multi-outcome Kelly, at most 50 %
deployed, fills checked against recorded depth, taker fee per order, hold / edge-flip exit,
fresh bankroll per event-round, $1,000), except that **only NO contracts may be bought**
(`Engine(sides="no")`, `kelly_targets(..., sides="no")`, Kelly re-solved with only NO legs).
Replayed on the recordings with `pgasim.live` after the fact; the live paper engine itself keeps
trading both sides for H2b. Two signals, each its own hypothesis:
* **H4 (model):** the round-leader blend (w = 0.623) and winner blend (w = 0.698) as registered.
* **H4m (model-free fade):** the power-de-vigged market mid itself. Buying NO where the raw bid
  is above the de-vigged probability is a pure overround / longshot fade.

**Metric.** G = mean ln(1 + R) per event-round (round leaders) and per event (winners), bootstrap
95 % CI over those units. Also reported (descriptive): the NO-side share of P&L in the two-sided
H2b ledger.

**Evaluation.** Round leaders after 60 event-rounds (same time as H2b); winners after 20 events.
**Pass** (each market and signal separately): G > 0 with the bootstrap lower bound > 0; still
positive after dropping the best unit; the ledger reconciles. H4 additionally needs G above H4m
(the model must add something over the fade).

## Exploratory: YES vs NO side of H2 / H3 (2026-11-29)

Not a test: both test halves were already seen. `python -m scripts.explore_side_split 1000`
(registered rules, hold / edge-flip exit, $1,000 per unit). (1) splits each two-sided run's P&L
by the side of the contract; (2) re-runs with purchases restricted to one side (Kelly re-solved
with only that side). The round-leader two-sided rows reproduce H2 exactly; the winner rows
differ from the H3 table above because H3 was scored before the market panel was rebuilt (see
the H3 correction note below).

**(1) Where the two-sided P&L comes from** (mean per unit, % of bankroll, 95 % CI over units):

| Market | Half | Signal | Total | YES part | NO part | YES / NO staked |
|---|---|---|---|---|---|---|
| leader | fit | blend | +4.63 % | +3.97 % [+1.02, +7.68] | +0.65 % [-1.02, +2.17] | $77 / $149 |
| leader | **test** | **blend** | +1.82 % | **+1.82 %** [-0.70, +5.09] | **+0.00 %** [-1.12, +1.17] | $96 / $120 |
| leader | test | market | -1.20 % | -0.03 % | -1.17 % [-2.38, -0.29] | $4 / $65 |
| winner | fit | blend | +1.98 % | +1.14 % [-0.18, +2.99] | +0.84 % [-0.48, +2.22] | $19 / $275 |
| winner | **test** | **blend** | +3.65 % | **+3.54 %** [+0.37, +7.57] | **+0.11 %** [-0.89, +1.12] | $61 / $301 |
| winner | test | market | +0.77 % | +0.87 % | -0.10 % [-0.68, +0.61] | $8 / $94 |

**(2) One side only**, G = mean ln(1 + R), bootstrap 95 % CI:

| Market | Half | Signal | Both | YES only | NO only |
|---|---|---|---|---|---|
| leader | fit | blend | +3.70 % | +5.19 % [+2.19, +8.70] | +0.70 % [-1.29, +2.31] |
| leader | test | blend | +1.39 % | +1.24 % [-1.29, +4.01] | -0.33 % [-2.10, +1.39] |
| leader | fit | market (fade) | -1.78 % | -0.03 % | **-1.94 %** [-3.82, -0.46] |
| leader | test | market (fade) | -1.30 % | -0.12 % | **-1.23 %** [-2.60, -0.29] |
| leader | test | simulator | +2.08 % | +2.47 % | -0.76 % |
| winner | fit | blend | +1.75 % | +2.08 % [-0.40, +5.05] | +0.70 % [-0.76, +2.21] |
| winner | test | blend | +2.93 % | +5.53 % [+1.48, +10.20] | -0.55 % [-1.92, +0.82] |
| winner | fit | market (fade) | -0.26 % | +0.09 % | -0.28 % [-1.02, +0.49] |
| winner | test | market (fade) | +0.64 % | +0.76 % | -0.12 % [-0.69, +0.54] |
| winner | test | simulator | +2.71 % | +4.52 % | -0.07 % |

Reading: the NO side earns about nothing with any signal (between -0.8 % and +0.7 % per unit,
every CI spanning 0), while taking most of the capital (winners: $301 of $362 staked per event
on the test half). The model-free longshot fade (NO where the raw bid exceeds the de-vigged
probability) loses on round leaders in both halves, CI excluding 0: the overround is smaller than
spread plus fees. All of the H2 / H3 edge is on the YES side. The winner YES-only test figure
(+5.53 %) rests on a few longshot YES fills settling at $1 (two events give +45 % and +47 %) and
was found on a seen test half; it is a candidate for a forward registration, not a result.
H4 / H4m (above) were registered before these numbers were computed and are unchanged.

## H3 / H3b correction: re-scored on the current market panel (2026-11-29)

The H3 table above was produced before commit `b299fb90` rebuilt `market_panel_1h` and
`audit_market_vs_b0` (snapshot fixes, KNOWN_ISSUES #26), and `scripts.backtest_winner` was not
re-run then. Re-run now, same rules and registered constants (w = 0.698, k = 1.133), nothing
refitted: `python -m scripts.backtest_winner 1000`. The fit half gains one event (34 instead of
33; one 2025 event now passes the 90 % quoted filter); the test half is the same 39 events, of
which 32 change (blend, hold), 10 by more than 3 points and three by +17 to +47 points (longshot YES
contracts that settled at $1 were bought in the new panel, at the Valero Texas Open, Travelers
and one other 2026 event).

| Exit | Signal | Fit (34) | Test (39) | Test 95 % CI | Test w/o best | Previously (test) |
|---|---|---|---|---|---|---|
| hold (H3) | **blend** | +1.75 % | **+2.93 %** | -0.21 .. +6.75 | +1.98 % | +1.74 % |
| hold | market itself | -0.26 % | +0.64 % | -0.55 .. +2.38 | -0.07 % | +0.88 % |
| hold | sharpened | +0.42 % | -0.17 % | | | +0.88 % |
| hold | stale blend | -1.53 % | -4.89 % | | | -2.78 % |
| hold | simulator | +2.36 % | +2.71 % | | | +1.20 % |
| take profit (H3b) | **blend** | +2.00 % | **+1.51 %** | -1.13 .. +4.36 | +0.67 % | +1.42 % |
| take profit | market itself | -0.28 % | +0.65 % | | | +0.91 % |

Verdict unchanged: **both fail** (bootstrap lower bound below 0). H3 now beats every placebo
including the simulator alone, and stays positive without the best event, so the lower bound is
the only criterion it misses. H3b is still no better than holding. The earlier remark that the
market-itself placebo is clearly positive no longer holds on the test half's lower bound
(+0.64 %, CI spanning 0).

## H5: winner markets, buying YES only (registered 2026-11-29)

**Origin (why the prior is moderate, not high).** In the exploratory side split above, YES-only
on winner markets gave test G +5.53 % per event (CI +1.48 .. +10.20) and fit G +2.08 % (CI
-0.40 .. +5.05). It was chosen after seeing both halves, as the best of 18 variants, and rests on a
few longshot YES fills settling at $1 that hourly candles cannot confirm were fillable. Nothing in
this entry is scored on data seen before this date.

**Data.** Kalshi tournament-winner markets of every PGA Tour event starting on or after
2026-12-01, from the live recordings (`data/live/`: ESPN hole-by-hole and Kalshi top of book every
60 s, order books every 5th poll). An event counts if its recording runs from at least 1 h before
the first round-1 tee time to settlement with no gap over 2 h; events failing this are listed
with the result and excluded, decided before their P&L is computed.

**Signal.** The H3 blend: power-de-vigged mid^(1 - w) x winner simulator v2^w, w = 0.698,
renormalised over alive players. No refitting.

**Rules.** H3 (hold) exactly, except that **only YES contracts may be bought** (Kelly re-solved
with YES legs only: `Engine(sides="yes")` replayed on the recordings, `kelly_targets(...,
sides="yes")`): edge >= 1c after fees, 0.25 multi-outcome Kelly, at most 50 % deployed, sell a
held YES only when the edge has flipped (p < bid - fee - 1c), otherwise hold to settlement; taker
fee on every order; fresh $1,000 per event (also reported at $10,000). Fills are checked against
the recorded book: a buy fills only against displayed ask depth at or below the limit in the
first recorded book after the decision, at most the displayed size.

**Metric.** G = mean ln(1 + R) per event, bootstrap 95 % CI over events.

**Placebos** (same YES-only rules, different signal): (a) the market itself (de-vigged mid),
(b) the sharpened market p^k, k = 1.133, (c) the blend with the simulator one hour stale.

**Evaluation** once 40 qualifying events have been recorded. **Pass:** G > 0 with the bootstrap
lower bound > 0; G above every placebo; still positive after dropping the best event; the ledger
reconciles (cash + settled payouts = final bankroll, to the cent).

**Also reported, not pass criteria:** the two-sided H3 rules on the same events and the paired
difference YES-only minus two-sided (bootstrap CI over events), to show whether dropping NO is what
helps; the share of P&L from contracts bought at 3c or less; how many intended orders the recorded
depth would not have filled.

## H2c / H3c / H4c: execution and universe correction (registered 2026-12-05)

**Why.** An audit of the 2026 replay found that the backtests' execution and trading universe
favoured the strategy (docs/KNOWN_ISSUES.md #2, #3, #16, #29, #30): the fill test compared the limit
with the next candle's ask low, which almost always equals the decision quote, so nearly every
order filled, including stale asks nobody traded at; the volume cap used the hour *after* the
order; the candle universe was the markets with > 100 contracts traded over their whole life
(hindsight), and unquoted players' model probability was spread over the quoted ones; a market
with no ask was dropped even when it was the near-certain leader; YES and NO could be held on the
same market. This entry is written and committed **before** H2 and H3 / H3b are re-scored with
it. Registered constants are unchanged (blend weights 0.623 / 0.698, sharpening 1.210 / 1.133,
`EDGE` 1c, `KELLY` 0.25, `MAX_DEPLOYED` 0.50, `FILL_SHARE` 0.25). The re-score is a correction: it
can confirm or downgrade the H2 / H3 / H3b verdicts, not turn a failure into a pass.

**Rules re-scored with** (`scripts.backtest_round_leader`, `scripts.backtest_winner`, shared
code in `pgasim/markets/backtest.py`):
1. A limit fills only if the next hour's candle (the first starting at or after t, i.e. ending
   in [t + 1 h, t + 2 h)) traded at or
   through the limit in YES terms (YES buy / NO sell: lowest traded price <= limit in YES terms;
   YES sell / NO buy: highest traded price >= it), with volume in that hour, at the limit.
2. `FILL_SHARE` applies to min(volume of the hour ending at t, volume of the fill hour); 0 if no
   candle ended in the hour before t.
3. A market is tradable and de-vigged at t only if more than 100 contracts traded in candles
   ending at or before t.
4. The quoted blend (and each placebo signal) is scaled to 1 - U, U = model probability of alive
   players outside the usable quoted set; Kelly treats 1 - sum as "none of these". The
   market-only placebos therefore carry model information (U) and are not model-free (2026
   round-leader panel: mean U 11.7 % fit, 7.5 % test; U > 3 % in 47-48 % of hours). The `guard3`
   sensitivity (no decision while U > 3 %) is the comparison in which that contamination is at
   most 3 %; each H2c / H3c result states this next to the placebo rows.
5. A market with no ask and bid >= 50c is priced at (bid + 1) / 2; with a lower bid it is dropped
   (its mass counts in U). YES purchases stay impossible while the ask is $1.
6. YES and NO held on the same market are netted (each pair redeemed for $1 at once).

**Sensitivities** (reported next to the result, not pass criteria; `--sensitivity`): fills only
strictly through the limit (`strict`); every fill 1c worse than the limit (`slip1`); no decision
while U > 3 %, the live engine's guard (`guard3`). Each re-score is also reported without the T1
suspect rounds (`--exclude-suspect`, see T1); if the two disagree on pass / fail, the verdict is
"inconclusive", not a downgrade.

**Scope.** H2c re-scores H2 (round leaders, fit Jan-Jun / test Jul-Nov 2026), H3c re-scores H3 /
H3b (winners, fit 2025 / test 2026), on the same panels rebuilt with rule 5 (`scripts.audit_markets`,
`scripts.compare_round_leader`). The forward tests H2b, H4c (H4 / H4m) and H5 keep fills against
the recorded book (`LiveFeed.fillable`), not rules 1-2; items 4-6 change shared engine code
(`Engine.blend`, `Engine.market_probs`, `Book.trade`) and apply to them from this commit, before
any of them is scored. Note on H5's fill text ("first recorded book after the decision"):
`LiveFeed.fillable` scans every recording in the 60 min after the order and fills against the
first one whose top of book is at or through the limit, up to its displayed size. That is the
code H5 will be scored with; it is documented here rather than changed.

## T1: hole-timing correction (registered 2026-12-05)

**Why.** Every historical score and backtest sees ESPN holes at an *estimated* completion time
(ESPN history has no hole timestamps; docs/KNOWN_ISSUES.md #5). The audit of the 2026 replay found
the old estimate (tee time + 14 / 16.7 / 17.5 min per hole by group size, no posting delay) ran
early and the results are very sensitive to it: shifting every completion time by +10 min took the
season replay from 15.3x to 4.7x. Weather-suspended rounds, finished the next day while ESPN
keeps the original tee times, were seen up to a day early. **Origin, stated plainly:** the
correction below was prototyped on the 2026 replay, whose round-leader P&L (both halves) was seen
while it was designed (exploratory: 15.30x -> 1.35x with pace + lag, 1.13x with the anchors).
This entry fixes the rule before the registered tests are re-scored with it; those re-scores are
labelled robustness checks of H2 / H3 / H3b, not new out-of-sample results, and can only confirm or
downgrade a verdict.

**Anchors** (`scripts.fit_pace` -> `data/processed/timing_anchors.parquet`). Kalshi 3-ball,
same-group head-to-head and round-score markets (YES outcomes of "shoot under X.5" only) close a
few minutes after the group finishes; one anchor per (event, player, round) with 18 holes, the
earliest close. An anchor is used only if *staggered* (no other tee group's anchor within 5 min,
because Kalshi closes in batches) and *valid* (not more than 60 min after the round-leader
close, not more than 2 days after the event's last day). Round-leader markets give one close per
event-round, an upper bound on the round's end: used to delay, never to fit or sharpen. Kalshi
codes map to ESPN through the winner market's code (KNOWN_ISSUES #4), else by date + name tokens,
then field-name match; every mapping must put the closes inside the event's dates and match at
least half of the names.

**Fit rule (fit half only: events starting before 2026-07-01).** Group size g = players per
(round, tee time, starting hole); more than 4 (tee times shared across courses) -> the event-round's
modal size of at most 4; clipped to 2..3. PACE[g] = median of (close - tee) / 18 over staggered
anchors in clean event-rounds (median residual against a first-pass median pace within 60 min,
which excludes suspended rounds); LAG[g] = 80th percentile of close - (tee + 18 PACE[g]) over the
same anchors, in whole minutes. Estimate: done = tee + order x PACE[g] + LAG[g], made monotone per
(event, player). Fitted values (1,003 anchors, 12 events): **PACE = {2: 14.22, 3: 17.50} min per
hole, LAG = {2: 10, 3: 33} min**, written into `pgasim/data/snapshots.py`. Check: on the test half,
8.7 % of 1,810 staggered anchors finish more than 10 min after the estimate (old constants:
35.6 %); fit half 11.6 % (old: 44.7 %).

**Delays (delay-only, `pgasim/data/timing.py`).** Per event-round with anchors: residual
e = max(0, (close - 3 min) - estimated finish of that player's round); anchors ordered by estimated
finish, e carried forward as a running maximum; a hole estimated at t is delayed by the running
maximum at the first anchor estimated to finish at or after t (after the last anchor, the overall
maximum); anchors with the same estimated finish (e.g. groups teeing off together from the 1st
and 10th tees) share their largest residual. If the round-leader close is SUSPEND_H = 2 h or more
after the round's estimated end (suspended round), the holes estimated after A - 30 min are
delayed by that residual, A = the latest actual finish (close - 3 min) of an on-time staggered
anchor of the round (residual < 60 min: play up to A went ahead); with no on-time anchor, every
hole of the round is delayed (a *suspect* round, `timing.suspect_rounds`). With a smaller positive
residual, a round with no on-time staggered anchor has every hole delayed by it (lateness builds up
during the day and nothing shows when); a round with an on-time anchor has the holes of its last
estimated hour delayed by it. In 2026, 11 event-rounds take such a whole-round delay of 6-97 min
(4 of them in the round-leader test half; `scripts.check_timing`, which gives every figure in this
paragraph). Checks (an anchor is late if its actual finish, close - 3 min, is more than 5 min
after its estimated finish). Leave-all-out, every staggered anchor of a round hidden: in the 24
anchored rounds with a residual between 0 and 2 h, 3.2 % of their 934 anchors are late
(last-hour rule: 10.1 %); in rounds with no positive residual, 2.6 % of 1,007. Leave-one-tee-group-out,
one tee group's anchors hidden and every other anchor kept: 3.0 % of all 2,847 staggered anchors
are late (fit half 2.5 %, test half 3.3 %; 4.1 % in the 24 rounds above, where the remaining
on-time anchors keep the last-hour rule).
The per-player running maximum is then
re-applied, so a late round pushes the next. No hole is ever moved earlier. Rounds without
anchors (everything before March 2026) keep the pace estimate. A hook (`timing.observed`) lets
observed hole times replace the estimate when a source exists; none is wired in.

**Sensitivity** (reported next to each re-score, not a pass criterion): median pace + 3 min
(`PGASIM_TIMING=median3`), the bound in the other direction; and the primary estimate without
the anchor delays (`PGASIM_TIMING_ANCHORS=0`). Under either setting every table derived from the
hole times is written and read with a suffix (`_median3`, `_noanchors`; `snapshots.timing_tag`),
so a sensitivity run never overwrites the primary outputs. **Exclusion:** every T1, H2c and H3c re-score is
also reported without the suspect rounds (whole round delayed, the model blind while the market
saw play; 17 event-rounds in 2026, 2 of them in the round-leader test half;
`timing.suspect_table`; the 11 whole-round delays under 2 h above are not suspect rounds and stay
in): round-leader scores and backtests drop those event-rounds
(`--exclude-suspect`, `scripts.compare_round_leader`), winner scores and backtests drop the
snapshot hours from the round's first tee time to its round-leader close (`timing.suspect_mask`).
The round-leader close is the event's own later information, so it is used only to delay or to
exclude. **Verdict rule:** if the all-rounds and the suspect-excluded results disagree on pass /
fail, the correction's verdict is "inconclusive", not a downgrade.

**Scope.** `hole_times` feeds `snapshots_1h` (all model scores), `eval_round_leader` (its
conditions now use the same estimate instead of its own 16.7 min/hole), `HistoricalFeed` and
therefore `build_playback`. The live path (`LiveFeed`) is unchanged: it times holes by their first
appearance in the recordings. Model-only results (eval_sim, round-leader log loss) are re-run and
reported as corrections. The constants above change only by a new registration.

## Amendments before the H2c / T1 re-scores and the forward tests (2026-12-05)

Written and committed before any of H2c, H3c, H4c, T1, H2b, H4 / H4m or H5 is scored with the
code below. The H2c and T1 entries above are not edited; these notes extend their scope.

**(a) I9 / I12 scope note.** Two implementation fixes land with the re-score code.
(1) Event mapping (`match_events`, `pgasim/markets/audit.py`; docs/KNOWN_ISSUES.md #4): Kalshi
events titled as a qualifier, playoff, skins game, LIV or Asian Tour event are skipped, names are
scored by strong-token overlap with weak-token Jaccard as the tie-break, and only the best Kalshi
event is kept per ESPN event. Over every season exactly three ESPN events change: the 2026 PGA
Championship now maps to `PGC26` (it took `USODALP26`, a U.S. Open qualifying playoff, as its
code), the 2026 Open to `THOC26` and the 2025 Open to `KXTHEOPEN-25` (both were unmatched).
Consequences: The Open 2026 enters H2's test half (round-leader markets exist; `compare_round_leader`
already reached the PGA Championship's round markets through its other matched row), and the 2025
Open enters H3's fit set. (2) Kelly solver (`kelly_targets`, `pgasim/markets/backtest.py`;
KNOWN_ISSUES #33): the L-BFGS-B solve, whose sizes differed across scipy builds, is replaced by a
deterministic log-barrier Newton method on the same objective; orders are `int(x + 1e-6)`
contracts. Sizes move slightly (the new solution is never worse on the objective). Both changes
are part of the H2c / H3c / H4c re-scores and of the engine used by H2b, H4c and H5; neither
changes a rule or a registered constant.

**(b) Test-half usage log; the 2026 test half is spent.** After H2 was registered and scored
(2026-11-28), these analyses looked at results on the round-leader test half (events starting
2026-07-01 to 2026-11-30) and, for winners, on 2026:
1. H3 / H3b correction (2026-11-29): registered H3 re-scored on the rebuilt winner panel (2026).
2. Exploratory YES vs NO split of H2 / H3 (2026-11-29, `scripts.explore_side_split`).
3. Audit of the 2026 replay (December 2026): `data/playback` and the desk's season chart over
   both halves, with timing shifts, slippage, volume-cap variants and a weather-suspension flag
   scored on the season multiple and on H2's test G (KNOWN_ISSUES #5, #16, #31, #32).
4. T1 prototype: pace, posting lag and anchor delays scored on the replay (both halves) while
   designed (stated in the T1 entry).
5. H2c design: the execution and universe fixes prototyped on H2's fit and test halves.
6. Season prototype: one shared account, settlement at Kalshi time and the I9 mapping scored on
   the 2026 replay (both halves).

These choices were made with the test half in view, so **the 2026 round-leader test half (and the
2026 winner test set) is spent**: the H2c, H3c, H4c and T1 re-scores are registered corrections
that can confirm or downgrade a verdict, never establish an edge. Any new variant is judged only
on forward recordings (H2b, H4c, H5) or on a new forward test registered before its data exists.
Every other 2026 figure, including the season replay (`scripts.build_season`,
`data/playback/season.json`, the desk's season card), is exploratory.

**(c) Settlement at Kalshi's time (engine amendment for H2b, H4c, H5).** `Engine.step` now settles
a round-leader book when Kalshi settled that round's markets, at Kalshi's settlement values
(`feed.round_settlement`): `HistoricalFeed` uses the last `settlement_ts` and the
`settlement_value` of the round's leader markets (`kalshi_markets`); `LiveFeed` uses the first
recording in which every market of the round's leader event has a result (the recorder now also
keeps `settlement_value_dollars`; without it YES pays 1, or 1/N rounded down to the cent for N
tied YES results). The recorder keeps polling a Kalshi event after it leaves Kalshi's open list
until one recording shows every result, and keeps a finished tournament's events (all of them,
in its folder) for up to 72 h until all are settled, so the round and winner results are
recorded. The engine settles from ESPN scores (`Engine._round_payouts`: every alive player through
18 x r holes) only when the feed has no Kalshi settlement for the round: for a historical feed at
once (it has one for all 117 2026 rounds), for live recordings only once no Kalshi result has
appeared 12 h after ESPN first showed the round complete (`SETTLE_WAIT`; source `espn-timeout`;
2026: Kalshi settled every round within 6.7 h of its T1-estimated end; `scripts.check_timing`). Before, a book could wait for
an ESPN hole that was never posted while the next round's book traded (KNOWN_ISSUES #31). In the
per-event engine `MAX_DEPLOYED` applies across all unsettled round books of the event plus their
pending buy orders, measured on the bankroll after the last settlement (before: per book, so
R(r+1) could trade while R(r) was unsettled and the two together could exceed 50 %; in 11 of the
79 2026 R1 / R2 rounds Kalshi settled after the next round-leader book's trading window opened,
17 of 117 counting R3 against R4's first tee; `scripts.check_timing`); the winner shadow book
keeps its own cap. A book's `cost` is its net cash outlay: sales subtract proceeds net of their
fee (before: gross), a redeemed YES/NO pair subtracts its $1; this applies to the backtests
(H2c / H3c) and to the engine. The per-round metric is unchanged: R = P&L / the book's starting
bankroll, each round book sized off the bankroll after the previous settlement. The account
mode of the engine (`Account`, one bankroll and one `MAX_DEPLOYED` cap across concurrent events)
is used only by the exploratory season replay, not by any registered test. A replay of live
recordings sees what the live run saw at each frame: `LiveFeed.round_settlement(r, t)` reads only
recordings stamped at or before the frame time t (before, a Kalshi result recorded later
suppressed the `espn-timeout` fallback the live run would have taken), and `LiveFeed.times` also
gives frames, hourly, for the Kalshi recordings made after the last scoreboard (the 72 h carry),
so a settlement recorded then is processed.

**(d) Side attribution of redeemed pairs.** `pgasim.markets.backtest.side_pnl` is the one
attribution of a book's P&L to YES and NO: the $1 of each redeemed YES + NO pair (H2c rule 6) goes
half to each side, so YES + NO = the total. `Engine._settle` already did this;
`scripts.explore_side_split` left redemptions out of both sides (KNOWN_ISSUES #30) and now uses
`side_pnl` (new column `pnl_pair`). This changes the descriptive numbers of the 2026-11-29
exploratory YES vs NO split when it is re-run; that entry is not edited, and its re-run figures are
reported as a correction below it.

## Results (2026-12-05): H2c / H3c re-scores, T1 corrections, side-split correction

Run on commit `48619924` (the H2c / H3c / H4c, T1 and amendment entries above were committed
before any of this was computed). Commands, in order: `python -m scripts.check_timing`,
`python -m scripts.fit_hole_tables`, `python -m scripts.eval_sim 2016 2026`,
`python -m scripts.audit_markets`, `python -m scripts.compare_market v2`,
`python -m scripts.eval_round_leader 2026 2026 hourly`, `python -m scripts.compare_round_leader`,
`python -m scripts.backtest_round_leader 1000` (also `10000`, `1000 --exclude-suspect`,
`1000 --sensitivity strict|slip1|guard3`), `python -m scripts.backtest_winner 1000` (also
`--exclude-suspect`, `--sensitivity strict|slip1|guard3`), `python -m scripts.explore_side_split`,
`python -m scripts.build_playback 2026 --rebuild`, `python -m scripts.build_season 2026`. The
`median3` timing sensitivity re-ran `build_snapshots`, `eval_sim 2016 2026`, `audit_markets`,
`eval_round_leader 2026 2026 hourly`, `compare_round_leader`, `backtest_round_leader 1000` and
`backtest_winner 1000` with `PGASIM_TIMING=median3`. Every backtest asserted its ledger per unit
(cash + settled payouts = final bankroll) and completed. The `PGASIM_TIMING_ANCHORS=0` sensitivity
(T1) was not run.

Summary: **H2c failed, H3c failed** (both exits). The all-rounds and suspect-excluded results
agree on both, so the "inconclusive" rule does not apply. The corrections downgrade H2 from
"failed narrowly" to failed: the blend's G is negative on the test half and below every
market-only placebo. The round-leader log-loss gain over the sharpened market survives the T1
re-timing (smaller); the winner gain does not.

### H2c result: **FAILED**

`scripts.backtest_round_leader`, G = mean ln(1 + R) per event-round, bootstrap 95 % CI over
event-rounds, registered constants (w = 0.623, k = 1.21):

| Half | Signal | G at $1,000 | 95 % CI | w/o best | G at $10,000 | 95 % CI |
|---|---|---|---|---|---|---|
| fit (40) | blend | -1.29 % | -4.59 .. +2.21 | -2.10 % | -1.31 % | -4.13 .. +1.48 |
| fit | market (a) | -0.71 % | -2.42 .. +1.05 | | -0.64 % | |
| fit | sharpened (b) | -0.18 % | -2.16 .. +1.86 | | -0.00 % | |
| fit | stale blend (c) | -2.49 % | -6.13 .. +1.28 | | -2.51 % | |
| fit | simulator (d) | -3.77 % | -7.64 .. +0.30 | | -3.05 % | |
| **test (45)** | **blend** | **-2.07 %** | **-4.33 .. +0.25** | -2.51 % | **-0.67 %** | **-3.12 .. +1.82** |
| test | market (a) | -1.55 % | -3.19 .. -0.33 | | -0.89 % | -1.83 .. -0.05 |
| test | sharpened (b) | -1.95 % | -4.02 .. -0.10 | | -1.18 % | |
| test | stale blend (c) | -1.77 % | -4.38 .. +0.88 | | -1.37 % | |
| test | simulator (d) | -2.66 % | -5.48 .. +0.39 | | -1.93 % | |

Test half, blend at $1,000: traded in 45 of 45 event-rounds, 9.5 fills and $463 staked per round
(net cash outlay, amendment (c)), fees $8.6.

Against the pass criteria (test half, $1,000): G > 0 **no**; lower bound > 0 **no**; above every
placebo **no** (below the market, sharpened and stale placebos; above the simulator alone);
positive without the best event-round **no**; ledger reconciles yes. **Failed.**

**Placebo caveat (rule 4, N6).** The market-only placebos are scaled to 1 - U with the model's U,
so they carry model information (2026 round-leader panel: mean U 11.7 % fit, 7.5 % test). In the
`guard3` run, where that contamination is at most 3 %, the blend still trails both market-only
placebos (test: blend -1.67 %, market -0.25 %, sharpened -0.37 %), so the ordering is not an
artefact of the contamination.

**Sensitivities** (test half, $1,000 unless stated; not pass criteria):

| Run | blend G | 95 % CI | market | sharpened | stale blend | simulator |
|---|---|---|---|---|---|---|
| primary | -2.07 % | -4.33 .. +0.25 | -1.55 % | -1.95 % | -1.77 % | -2.66 % |
| suspect rounds excluded (`--exclude-suspect`) | -2.07 % | -4.45 .. +0.21 | -1.55 % | -1.95 % | -1.77 % | -2.66 % |
| `strict` (fills strictly through the limit) | -2.39 % | -4.67 .. -0.06 | -1.58 % | -2.20 % | -1.73 % | -3.68 % |
| `slip1` (every fill 1c worse) | -3.61 % | -5.75 .. -1.40 | -1.76 % | -2.32 % | -3.34 % | -6.04 % |
| `guard3` (no decision while U > 3 %) | -1.67 % | -3.95 .. +0.60 | -0.25 % | -0.37 % | -2.11 % | -2.41 % |
| T1 `median3` timing (`PGASIM_TIMING=median3`) | -1.52 % | -3.85 .. +0.79 | -1.29 % | -1.54 % | -0.75 % | -2.18 % |

Suspect-round exclusion: 17 suspect rounds are listed, 6 of them in the round-leader panel, all
in the fit half (fit 40 -> 34 event-rounds; fit blend -1.82 %, CI -4.36 .. +0.99). The two
test-half suspect rounds (World Wide Technology R2, RSM Classic R3) have at most 3 hourly
snapshots under the delayed timing and are not among the 45 test event-rounds, so the test rows
are the same event-rounds (CIs differ only by the bootstrap draw). Fit half under the other
sensitivities: strict -0.89 %, slip1 -2.54 %, guard3 -0.42 %, median3 -0.47 %.
Pass / fail agrees in every run (G < 0 throughout), so the verdict is not "inconclusive".

### H3c result: **FAILED** (hold and take profit)

`scripts.backtest_winner 1000`, G per event, bootstrap 95 % CI over events, registered constants
(w = 0.698, k = 1.133). "Hold" is the H3 edge-flip exit (`flip` in the output), "take profit" the
H3b convergence exit (`converge`):

| Exit | Signal | Fit 2025 (34) | Test 2026 (39) | Test 95 % CI | Test w/o best |
|---|---|---|---|---|---|
| hold (H3) | **blend** | -1.01 % | **-3.31 %** | -5.14 .. -1.67 | -3.54 % |
| hold | market itself | -1.23 % | -0.84 % | -1.62 .. -0.11 | -1.00 % |
| hold | sharpened | -0.91 % | -1.00 % | -2.21 .. +0.22 | |
| hold | stale blend | -0.03 % | -3.09 % | -6.38 .. +1.35 | |
| hold | simulator | -2.77 % | -2.96 % | -4.68 .. -1.38 | |
| take profit (H3b) | **blend** | -1.93 % | **-4.08 %** | -6.83 .. -0.98 | -5.02 % |
| take profit | market itself | -1.28 % | -0.89 % | -1.64 .. -0.15 | |
| take profit | sharpened | -0.95 % | -1.05 % | | |
| take profit | stale blend | -2.58 % | -7.21 % | | |
| take profit | simulator | -2.36 % | -6.87 % | | |

Test, blend: hold 14.5 buys and 5.5 sells per event, $619 staked, fees $8.5; take profit 29.6
buys, 17.7 sells, $1,282 staked, fees $20.4. Against the criteria: G > 0 no, lower bound > 0 no
(the whole CI is below 0 for both exits), above every placebo no, positive without the best event
no. **Both fail.** The $10,000 run was not made for H3c (none was reported for H3 either).
Placebo caveat as for H2c (rule 4): the market-only rows are scaled by the model's 1 - U; in the
`guard3` run (contamination at most 3 %) the blend still trails both market-only placebos.

**Sensitivities** (test 2026, blend; placebos in brackets: market / sharpened):

| Run | hold G | 95 % CI | take profit G | 95 % CI |
|---|---|---|---|---|
| primary | -3.31 % [-0.84 / -1.00] | -5.14 .. -1.67 | -4.08 % [-0.89 / -1.05] | -6.83 .. -0.98 |
| suspect hours excluded (`--exclude-suspect`; 18,746 of 369,698 snapshot rows) | -3.78 % [-0.87 / -0.97] | -5.84 .. -1.91 | -4.58 % [-0.91 / -0.97] | -7.26 .. -1.59 |
| `strict` | -2.27 % [-0.84 / -1.01] | -4.06 .. -0.59 | -4.47 % [-0.89 / -1.07] | -7.17 .. -1.50 |
| `slip1` | -4.57 % [-1.30 / -1.58] | -6.35 .. -2.93 | -7.85 % [-1.34 / -1.68] | -10.80 .. -4.71 |
| `guard3` (run after the chain, same commit) | -1.30 % [-0.33 / -0.33] | -3.30 .. +0.70 | -2.44 % [-0.33 / -0.50] | -4.89 .. +0.35 |
| T1 `median3` timing | -0.97 % [-0.99 / -0.88] | -2.17 .. +0.09 | -1.22 % [-1.00 / -1.21] | -3.09 .. +0.64 |

The fit half is unchanged by the exclusion (no 2025 round has anchors). Under `median3` the fit
half is positive (hold +0.91 %, CI -0.97 .. +3.58; take profit +1.12 %) and the test half is
close to the market placebo; no run passes. Pass / fail agrees in every run.

### T1: model-only corrections

Hole-time checks (`scripts.check_timing`): 2,847 staggered anchors in 30 events (fit 1,037, test
1,810); leave-one-tee-group-out 3.0 % finish more than 5 min after the estimate (fit 2.5 %, test
3.3 %); 117 round-leader event-rounds, 28 suspended, 17 suspect (test half 2). Hole tables refitted
(`scripts.fit_hole_tables`: 22 / 32 / 30 bins for par 3 / 4 / 5).

| Score | Before T1 (MODEL.md, 2026-11-28) | T1 primary | T1 `median3` | T1, suspect rounds excluded |
|---|---|---|---|---|
| Winner simulator v2, 2016-2023 (356 events) | 2.639 | 2.639 | 2.635 | |
| Winner simulator v2, 2024-2026 (131) | 2.690 | 2.690 | 2.685 | |
| B0, 2016-2023 / 2024-2026 | 2.983 / 2.947 | 2.983 / 2.949 | 2.977 / 2.944 | |
| Kalshi 2026 (39): blend vs market | +0.069 (CI +0.016 .. +0.128) | +0.013 (CI -0.030 .. +0.061) | not run | +0.015 (CI -0.021 .. +0.052) |
| Kalshi 2026: blend vs sharpened | +0.060 (CI -0.009 .. +0.137) | +0.001 (CI -0.057 .. +0.070) | not run | +0.005 (CI -0.045 .. +0.057) |
| Round leaders, test (45): blend vs market | +0.093 (CI +0.044 .. +0.146) | +0.055 (CI +0.040 .. +0.072) | +0.056 (CI +0.017 .. +0.088) | +0.055 (45, same rounds) |
| Round leaders, test: blend vs sharpened | +0.078 (CI +0.027 .. +0.138) | +0.052 (CI +0.010 .. +0.095) | +0.053 (CI +0.005 .. +0.102) | +0.052 (same rounds) |
| Round leaders, fit: blend vs sharpened | | +0.012 (CI -0.045 .. +0.075; 40) | +0.027 (40) | +0.034 (34) |

Winner rows: `scripts.eval_sim 2016 2026` and `scripts.compare_market v2` (blend weight and
sharpening refitted on 2025 by that script's protocol: w = 0.636, k = 1.125; H3 keeps its
registered 0.698 / 1.133). Round-leader rows: `scripts.compare_round_leader`, whose protocol refits
the blend weight on the fit half: **w = 0.183** (`median3`: 0.249), k = 1.244, against the
registered 0.623 the H2c backtests use; the refitted weight is reported as exploratory and changes
no registered constant. The fit half has 40 event-rounds (49 in the 2026-11-28 run). The
round-leader log-loss result holds under every timing setting (lower bound above 0); the winner
blend no longer gains over the market or the sharpened placebo.

### Correction to the exploratory YES vs NO split (amendment (d))

`python -m scripts.explore_side_split` re-run with `side_pnl` and the H2c / T1 code (still
exploratory; both halves seen). Test half, two-sided blend, mean P&L per unit split by side:
round leaders -1.75 % = YES +0.27 % [-1.21, +1.97] + NO -2.02 % [-3.57, -0.44] ($36 / $427
staked); winners -3.10 % = YES -0.50 % [-1.00, -0.01] + NO -2.60 % [-4.19, -1.10] ($26 / $593).
One side only, G (test): round leaders blend YES -0.18 % [-2.52, +2.35], NO -2.13 %
[-4.08, -0.23]; market-only NO fade -1.53 % [-3.10, -0.33]; winners blend YES -4.30 %
[-6.74, -1.53], NO -2.70 % [-4.63, -0.87]; market-only NO fade -0.84 % [-1.62, -0.11]. The
2026-11-29 reading ("all of the edge is on the YES side"; winner YES-only +5.53 %) does not
survive the corrections: the winner YES-only test figure is now -4.30 %. H4 / H4m and H5 are
forward tests on live recordings and are not scored here (H4c, the H2c rules applied to them,
has no historical score).

### Exploratory: 2026 season replay

`python -m scripts.build_season 2026` (one $1,000 account over 38 events / 99 round books,
concurrent events on the same money): **0.59x** (fit 0.95x over 48 rounds, test 0.62x over 51;
without the best 1 / 3 / 10 rounds 0.44x / 0.28x / 0.13x); G -0.54 % per round (CI -2.47 ..
+1.44); peak open cost 49.9 % of the bankroll, no overlapping books. Fixed $1,000 per round: G
-0.57 % (CI -2.52 .. +1.40), fit -0.10 %, test -1.02 %. Exploratory (amendment (b)), not a test.

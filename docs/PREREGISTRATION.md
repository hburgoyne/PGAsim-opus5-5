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

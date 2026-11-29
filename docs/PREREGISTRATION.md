# Pre-registered tests

Each entry is written down **before** the test data is looked at. Results are appended below the
entry and the entry itself is never edited afterwards (git history is the record).

## Summary (status 2026-11-28)

| Id | Hypothesis | Data | Result |
|---|---|---|---|
| H1 | Top-5 / top-10 books under-priced before R1 (buy every contract at the ask) | 10 discovery + 33 test tournaments, 2026 | **Failed** (-34 % / -26 % on test) |
| H1b | H1 rule, forward | events after 2026-11-28 | pending (needs live recordings) |
| H2 | Trade round-leader markets with the model blend | fit Jan-Jun 2026, test Jul-Nov 2026 (45 event-rounds) | **Failed narrowly** (+1.4 % per round at $1k, CI -1.2 .. +4.1 %) |
| H2b | H2 rules, forward, on live recordings | from 2026-12-01, evaluated after 60 event-rounds | pending |
| H4 | Buy lesser-known players (OWGR > 20) priced 3-10c who are already close to the lead | Kalshi winner markets 2025-2026 (80 events) | **Failed** (-1.5c per contract, -27 %, CI -2.3 .. -0.6c) |
| H3 / H3b | Trade winner markets with the blend; hold vs take profit | fit 2025, test 2026 (39 events) | **Failed** (+1.7 % / +1.4 % per event, CIs include 0) |

Re-runs after the 2026-11-28 code review (appended under each entry; exploratory, the registered
results stand): H1 top 5 / top 10 -33.8 % / -25.0 %; H2 test +1.51 % (CI -0.65 .. +3.97 %); H3 /
H3b +1.65 % / +1.22 %. Verdicts unchanged.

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

### H1 re-run after the 2026-11-28 code review (the registered result above stands)

`python -m scripts.test_h1_topn` on the rebuilt tables (34 test events: event matching now finds
The Open). Registered rule: top 5 net -2.75 per book (CI -5.88 .. -0.77, -33.8 %), top 10 -3.53
(CI -6.91 .. -1.19, -25.0 %): still failed. **Exploratory, not the registered rule:** most of
that loss comes from placeholder listings (no bid, ask above 5c) and quotes older than 24 h, which
the registered rule ("no other filter") buys. With usable quotes only (as `quote_grid`), the test
books lose -0.86 per book (top 5, CI -1.52 .. -0.24, -14.8 %) and -1.29 (top 10, CI -2.13 ..
-0.40, -11.7 %). The conclusion (no model-free top-N edge) holds; the size of the registered loss
mostly measures placeholder listings, not top-N pricing.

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

### H2 re-run after the 2026-11-28 code review (exploratory; the registered result above stands)

A code review found bugs in the data, the round-leader simulator and the backtester, fixed in the
commits of 2026-11-28 (docs/KNOWN_ISSUES.md #28-#41). The test half had already been scored, so
this is **not** a new test: it shows how the registered result moves with the bugs fixed, with the
registered constants (w = 0.623, k = 1.21, EDGE, KELLY, MAX_DEPLOYED, FILL_SHARE) unchanged.
What changed: The Open 2026 was missing (event matching) and the 2025-26 Masters, U.S. Open and
The Open were missing from the snapshots (a tee-time filter), holes scored triple bogey or worse were dropped, the hole simulator counted the
field's skill twice and read the hole tables on a reversed skill axis, the backtest traded on
snapshots where the estimated state already had the round finished (estimated hole times can run
ahead of the real finish, KNOWN_ISSUES #5: e.g. John Deere R3 at 22:00), missing signals were
treated as p = 0, the off-hour pre-round decision could never fill, one hour's volume could be
used twice, bid and ask could come from different candles, and the stale-simulator placebo fell
back to the fresh simulator on about 18 % of rows (reviewer's count), and bid-only quotes ($1 ask)
were masked in the market panel (an older mid was carried forward). The backtest now skips
finished-round snapshots.

`python -m scripts.backtest_round_leader 1000` / `10000`, 53 fit and 48 test event-rounds, ledger
audited independently (`audit_book`):

| Half | Signal | G at $1,000 | 95 % CI | G at $10,000 | 95 % CI |
|---|---|---|---|---|---|
| fit | blend | +3.14 % | +0.98 .. +5.65 | +3.20 % | +1.05 .. +5.69 |
| fit | market / sharpened / stale / simulator | -0.26 / +0.40 / -0.73 / +3.51 % | | -0.28 / +0.44 / -0.71 / +4.25 % | |
| **test** | **blend** | **+1.51 %** | **-0.65 .. +3.97** | **+1.36 %** | **-0.47 .. +3.39** |
| test | market (a) | -0.47 % | -1.30 .. +0.21 | -0.22 % | |
| test | sharpened (b) | -0.48 % | | -0.24 % | |
| test | stale blend (c) | -0.91 % | | -0.51 % | |
| test | simulator (d) | +3.78 % | -1.33 .. +10.00 | +1.90 % | -1.28 .. +5.52 |

Test half without the best event-round: +0.64 % ($1,000). Same verdict: not passed (lower bound
below 0; below the simulator-alone signal). **Interpretation, stated plainly:** the edge exists
only while the model's information is fresh. With the simulator one hour stale the trading edge
turns negative (above) and the log-loss gain over the sharpened market disappears (docs/MODEL.md
3c: test +0.082 fresh, -0.008 one hour stale, CI -0.060 .. +0.049). A fast-information edge and a
look-ahead from estimated hole times (KNOWN_ISSUES #5) both look like this; hourly backtests on
estimated times cannot tell them apart. H2 was also registered after the round-leader log-loss
test half had been seen, on the same event-rounds, so "positive in both halves" is not
independent evidence. **H2b (real timestamps) is the only independent test.**

## H2b: forward test of H2 on live recordings (registered 2026-11-28)

Same rules, signal and parameters as H2 (w = 0.623, k = 1.21), no refitting, applied to every
PGA Tour round-leader market from 2026-12-01 on, using live-recorded ESPN leaderboards and
Kalshi order books (fills checked against recorded depth, decisions within 5 minutes of a
scoring update instead of hourly). Evaluated after 60 event-rounds with the H2 pass criteria.

### H2b amendment (2026-11-28, before any H2b data exists)

The engine H2b runs was corrected on 2026-11-28 (docs/KNOWN_ISSUES.md #28-#41): the round-leader
simulator's skill term and hole tables, holes scored triple bogey or worse, no decisions outside
H2's window (first tee - 1 h .. + 11 h) or once every alive player has finished the round, no
trading on missing model output, pending orders counted in sizing, one hour's volume shared by all
orders on a market, full engine state persisted across restarts. The signal's constants stay as
registered (w = 0.623, k = 1.21; no refitting, as H2b says), although w was fitted with the
uncorrected simulator (refitted on the fit half with the corrected one it would be 0.569,
`scripts.compare_round_leader`; not adopted). Evaluation unchanged: after 60 event-rounds, H2's
pass criteria.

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

### H3 / H3b re-run after the 2026-11-28 code review (exploratory; the registered result above stands)

`python -m scripts.backtest_winner 1000` on the rebuilt panel: 37 fit and 43 test events (2026 now
includes the Masters, PGA Championship, U.S. Open and The Open, which event matching, duplicate
Kalshi listings or a tee-time filter had excluded), registered constants w = 0.698, k = 1.133.

| Exit | Signal | Fit 2025 (37) | Test 2026 (43) | Test 95 % CI | Test w/o best |
|---|---|---|---|---|---|
| hold (H3) | **blend** | +1.78 % | **+1.65 %** | -0.68 .. +4.29 | +0.98 % |
| hold | market itself | -0.28 % | +0.60 % | -0.47 .. +2.22 | -0.04 % |
| hold | sharpened | +0.18 % | -0.08 % | | |
| hold | stale blend | -2.21 % | -4.25 % | | |
| hold | simulator | +0.87 % | +2.18 % | | |
| take profit (H3b) | **blend** | +2.06 % | **+1.22 %** | -1.04 .. +3.90 | +0.52 % |

Same verdict: failed (CIs include 0).

### Follow-up to the H2 re-run interpretation (2026-11-29, exploratory)

The statement above that "the log-loss gain over the sharpened market disappears" with a
one-hour-stale simulator kept the fresh blend weight. With hole times delayed and the weight
refitted on the fit half (`python -m scripts.check_hole_timing shift`), the test-half gain is
+0.068 / +0.057 / +0.053 / +0.042 nats at 15 / 30 / 45 / 60 minutes (all CIs above 0), and the
market's reaction to eagles and doubles lands within ~10-20 minutes of the estimated hole times
(`... reaction`; docs/MODEL.md 3c). So the information is mostly real, not look-ahead. The H2
backtest with the registered constants is negative from a 15-minute delay on (test -0.65 %), so
the tradable part is minutes-fast and within the historical timing uncertainty. H2b remains the
test.

## H4: lesser-known contenders are under-priced in winner markets (registered 2026-11-29)

**Origin.** The owner traded this by hand in one or two rounds in early 2026 with some success:
buying lesser-known players priced about 3-10c who had started well but whom the market "did not
believe in yet". That brief trial is too small to count as a discovery set, so all events are
used (owner's decision); no parameter below is fitted on the data, and the rule is fixed before
any number is computed. The market audit's favourite-longshot bias (longshots over-priced in
general) is the prior against it.

**Data.** Kalshi tournament-winner markets with hourly candles, 2025 and 2026: the events of
`market_panel_1h` whose winner is quoted (`audit_market_vs_b0.winner_quoted > 0.9`). Tickers
mapped to ESPN players with `pgasim.names.match`. Player state from `snapshots_1h` (estimated hole
times). World ranking from `owgr_weekly`: the latest week ending at least one day before the
event's start; players with no ranking count as outside the top 20. Top-N books are not used
(their candles exist only for markets with > 100 contracts traded, which depends on the outcome:
KNOWN_ISSUES #3).

**Entry rule (primary).** At each on-the-hour snapshot t from the first tee time of round 1 to
the first tee time of round 4, for each alive player:
* OWGR rank > 20 (or unranked);
* the player has completed at least 9 holes of the event, and in the state **one hour before t**
  (robust to the hole-time estimates, KNOWN_ISSUES #5) he is within 3 strokes of the lead among
  alive players;
* the usable Kalshi quote at t (last hourly candle at or before t; placeholder quotes dropped as in
  `quote_grid`) has an ask of at least 3c and at most 10c.
The first such snapshot per (event, player, round being played) is an entry: buy at the ask at t,
filled only if the next hour's candle has ask low <= that price (else no entry). Unit: one
contract per entry; Kalshi's taker fee for a 100-contract order (rounded up, per contract).

**Outcomes.**
* **Primary (hold):** net per contract = settlement payout - ask - fee. Mean per entry with a 95 %
  bootstrap CI resampling **events**. Also the return on cost.
* **Secondary (drift):** exit at the bid of the on-the-hour snapshot 12 h after entry (or the
  last snapshot before the winner is known, if sooner), minus the sell fee: net = exit - ask -
  both fees. Same CI.
* Reported each season separately.

**Comparisons (reported, not pass criteria).** (a) Top-20 players under the same price and state
conditions; (b) players outside the top 20 in the same price band who are **not** within 3 strokes
of the lead; (c) alternative "playing well" definitions for the primary group: within 5 strokes;
top 10 including ties; current round at least 3 under par after 9 or more holes of it.

**Pass criterion.** Primary hold net per contract > 0 with the CI lower bound > 0, **and**
positive in each season. Otherwise failed. Script: `scripts/test_h4_contenders.py` (written after
this entry is committed).

### H4 result (2026-11-29): **FAILED**

`python -m scripts.test_h4_contenders` (entries in `data/processed/h4_contenders.parquet`). Net per
contract, 95 % CI resampling events:

| Group | Entries | Events | Wins | Mean ask | Hold | 95 % CI | Return | Drift (12 h, at the bid) |
|---|---|---|---|---|---|---|---|---|
| **Primary: OWGR > 20, within 3** | 2,118 | 80 | 84 | 5.1c | **-1.47c** | -2.32 .. -0.57 | -27 % | -2.08c |
| primary, 2025 | 1,044 | 37 | 37 | 5.1c | -1.93c | -3.01 .. -0.72 | -35 % | -2.66c |
| primary, 2026 | 1,074 | 43 | 47 | 5.1c | -1.03c | -2.29 .. +0.26 | -19 % | -1.52c |
| (a) OWGR top 20, within 3 | 441 | 53 | 27 | 6.1c | -0.35c | -3.09 .. +2.69 | -5 % | -2.16c |
| (b) OWGR > 20, not within 3 | 2,397 | 80 | 60 | 4.1c | -1.90c | -2.55 .. -1.15 | -43 % | -2.47c |
| (c1) OWGR > 20, within 5 | 2,873 | 80 | 97 | 4.7c | -1.65c | | -33 % | |
| (c2) OWGR > 20, top 10 | 2,482 | 80 | 98 | 4.9c | -1.32c | | -25 % | |
| (c3) OWGR > 20, round <= -3 | 2,545 | 80 | 95 | 4.8c | -1.35c | | -27 % | |

(Wins count entries on the eventual winner; one winner can be entered in up to three rounds.)
Negative in every round (R1 -1.61c, R2 -1.47c, R3 -1.30c) and under every "playing well"
definition. The primary group wins 4.0 % of the time at a mean price of 5.1c (3-5c: 2.8 % at
3.5c; 5-7.5c: 5.0 % at 5.9c; 7.5-10c: 6.2 % at 8.9c): the favourite-longshot bias of the market
audit, slightly smaller for players near the lead than for those further back (b), and no
under-pricing. The drift exit is worse than holding because buying at the ask and selling at the
bid pays the spread and two fees. A few successful trades by hand are well within chance at these
prices (about 1 win in 20-25 entries).

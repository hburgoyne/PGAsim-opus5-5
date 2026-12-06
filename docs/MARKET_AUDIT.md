# Phase 0: Kalshi PGA Tour market audit

Data as of 2026-12-05: numbers re-run on 2026-12-05 after the T1 hole timing (snapshots tied to
the corrected hole times), the rebuilt Kalshi tables (candle price columns, event mapping: the
2026 PGA Championship and both Opens now matched) and the H2c quote rule (a market with no ask and
bid >= 50c priced at (bid + 1) / 2). Market vs B0 moved from -8.5 / -10.2 % to -10.3 / -13.8 %
(2025 / 2026): B0 scores worse (2026: 2.96 -> 3.01; it now sees holes later) and the market
better (2026: 2.66 -> 2.59; rebuilt panel). (The first
version of this audit reported the market 18-19 % ahead of B0, from snapshots with a NaN bug that
inflated B0's loss; the 2026-11-28 run fixed that.) Reproduce with `python -m scripts.audit_markets` after the fetch / build steps
in `docs/DATA.md` (raw tables in `data/processed/`). Prices are hourly candle closes of the yes
bid / ask, carried forward over hours without a candle; one-sided placeholder quotes (no bid, ask
above 5c) are dropped. Snapshots are causal: tied to ESPN's first tee time of each round.

## Verdict: **GO for modelling**, with a clear bar to beat and no free edge

* **Liquidity is not the constraint it was in F1.** 2026 winner markets traded a median
  **$4.6M per event** (54M contracts) and **$260M over 44 events**; majors $12-41M. Top-N and
  make-cut markets are much thinner (about 1M contracts per event in total).
* **The winner book is tight and close to fair** in 2026 (sum of mids 1.04-1.05 during play,
  1c spreads above 1c), so there is no free overround to harvest. 2025 was much looser
  (sum of mids 1.28-1.34, i.e. overpriced longshots).
* **The market is good:** its time-averaged winner log loss is **10-14 % below the naive
  leaderboard baseline B0** (2.62 vs 2.98 over 73 events; market better in 68 % of events,
  bootstrap CI over events of the gap 0.20-0.53 nats; computed from
  `data/processed/audit_market_vs_b0.parquet`, written by `scripts.audit_markets`). This is the bar for the model.
* **A favourite-longshot bias persists:** contracts priced under 0.5c win about half as often as
  priced; favourites priced 5-50 % win somewhat more often than priced. As in F1, a
  market-only "sharpened" signal is the first placebo any model must beat.
* **No model-free edge found.** The winner, top-N and make-cut books are mutually consistent at
  hourly closes; the one lead (cheap top-N books before R1) failed its pre-registered
  out-of-sample test (section 5).
* **Wave (draw) effects are real and sizeable** (section 6): a typical difference of 0.6 strokes
  per round between morning and afternoon waves, more than 1.5 strokes in one round in ten.

Kill criterion stays as in the brief: if the model plus one honest strategy round does not beat
the market-only sharpened placebo on log loss, stop.

## 1. Coverage

| Market type | Events | Markets | Contracts | First listed |
|---|---|---|---|---|
| Winner (`KXPGATOUR` + 2025 majors series) | 92 | 10,469 | 4,347M | 2025-02 |
| Round 1 / 2 / 3 leader | 42 / 39 / 39 | ~4,700 each | 346M / 89M / 51M | 2026-02 |
| Top 20 / 10 / 5 | 45 each | 5,348 each | 66M / 43M / 38M | 2026-01 |
| Head-to-head (single-round matchups) | 1,349 | 2,698 | 25M | 2026-02 |
| Golfer round score (over/under) | 76 | 3,137 | 22M | 2026-04 |
| Make cut | 38 | 4,907 | 17M | 2025-04 |
| 3-balls | 1,942 | 5,826 | 11M | 2026-03 |
| Props (eagle, bogey-free, hole-in-one, ...) | 83 | 1,738 | 9M | 2026-02 |
| Hole score | 45 | 2,430 | 3M | 2026-04 |
| Round top 5 / 10 / 20, top 40, winning score, playoff, cut line, margin, 5-balls | small | | < 2M each | 2026 |

Contract counts are not dollars: winner and leader markets trade mostly penny longshots. Dollar
volume is measured only for the winner series (section 2). Candles are fetched for winner,
top-N, make-cut, head-to-head and round-leader markets (non-winner kinds only where more than 100
contracts traded); round-leader markets are analysed in docs/MODEL.md 3c.

Kalshi golf was thin until the 3M Open in July 2025 (under 5M contracts per event before,
30-50M after). **Usable market history is therefore about 15 months: late 2025 plus 2026.**

## 2. Winner markets: size

| Season | Events | Median contracts | Median $ volume | Total $ volume |
|---|---|---|---|---|
| 2025 | 38 | 2.7M | $0.30M | $90M |
| 2026 | 44 | 54M | $4.6M | $260M |

Largest: Masters 2026 $41M, Masters 2025 $18M, U.S. Open 2026 $18M, PGA Championship 2026 $14M,
Travelers 2026 and FedEx St. Jude 2025 $13M each. Dollar volume = sum over hourly candles of contracts x mean trade price.

Where the dollars trade (both seasons): 51 % at prices of 30c and above, 26 % at 10-30c, 15 % at
3-10c, 7 % below 3c. By phase: **48 % in round 4**, 21 % round 3, 12 % round 2, 9 % round 1,
10 % before the event.

## 3. Book quality

Median over event-hours of the sum across players of bid / mid / ask (a fair book sums to 1):

| Season | Phase | Sum of bids | Sum of mids | Sum of asks |
|---|---|---|---|---|
| 2025 | R1-R4 | 0.68-0.94 | 1.28-1.34 | 1.73-1.92 |
| 2026 | pre-event | 0.78 | 1.12 | 1.49 |
| 2026 | R1 / R2 / R3 / R4 | 0.88 / 0.91 / 0.955 / 0.97 | 1.04 / 1.04 / 1.04 / 1.05 | 1.15 / 1.15 / 1.12 / 1.14 |

Median spread in 2026: 0.2c below 1c, 0.8-0.9c from 1c to 10c (0.1c ticks below 10c since the
2026 tick change), 1c above 10c (2025: 1-3c below 30c, median 72c above 30c, where 2025 books were
often one-sided). Fees: winner and majors series are
`quadratic_with_maker_fees`, all others plain `quadratic`.

## 4. How good is the market

Winner log loss (p floored at 1e-4) at causal snapshots, power de-vig of mids:

| Snapshot | Market (power) | Market (linear) | Uniform | Events | Median p(winner) |
|---|---|---|---|---|---|
| 1 h before R1 | 3.99 | 3.98 | 4.59 | 80 | 1.5 % |
| 1 h before R2 | 3.35 | 3.37 | 4.59 | 79 | 4.5 % |
| 1 h before R3 | 2.56 | 2.59 | 4.36 | 79 | 9.5 % |
| 1 h before R4 | 1.77 | 1.83 | 4.26 | 81 | 18.6 % |
| R4 + 4 h | 1.55 | 1.63 | 4.25 | 82 | 24 % |

Power de-vig beats linear late in the event, when the longshot overround matters most.

Calibration (power de-vigged mids, all snapshots pooled):

| Price band | Snapshots | Mean price | Win rate | Wins |
|---|---|---|---|---|
| < 0.5 % | 26,725 | 0.22 % | 0.11 % | 29 |
| 0.5-1 % | 2,787 | 0.72 % | 0.93 % | 26 |
| 1-2 % | 2,736 | 1.4 % | 1.3 % | 36 |
| 2-5 % | 2,044 | 3.1 % | 3.0 % | 62 |
| 5-10 % | 682 | 6.9 % | 8.2 % | 56 |
| 10-20 % | 413 | 13.4 % | 16.9 % | 70 |
| 20-50 % | 262 | 30 % | 29 % | 76 |
| > 50 % | 61 | 68 % | 75 % | 46 |

**Market vs B0 on hourly snapshots** (B0 = leaderboard logit on strokes behind / sqrt(holes
left), fitted on 2016-2023 only; time-averaged winner log loss, each event equal):

| Season | Events | B0 | Market | Market vs B0 |
|---|---|---|---|---|
| 2025 | 34 | 2.94 | 2.64 | -10.3 % |
| 2026 | 39 | 3.01 | 2.59 | -13.8 % |

For scale: B0 scores 2.98 on 2016-2023 and 2.95 on 2024-2026 over all events (uniform 4.5). In
F1 the model was -32 % against its best naive baseline; here the market is -10 to -14 % against
B0 (T1 `median3` timing: -8.9 / -13.0 %, `PGASIM_TIMING=median3 python -m scripts.audit_markets`). Golf has far more noise per event than F1, so naive baselines are relatively stronger.

## 5. Cross-market consistency

Top-N markets pay every tied player in full, so a fair book pays out more than N contracts on
average (ESPN 2016+: top 5 6.0, top 10 11.6, top 20 22.4, make cut ~70). Median sum of mids at
causal snapshots over all 44 tournaments of 2026 with top-N markets:

| Book | Before R1 | Before R2 | Before R3 | Before R4 | Fair |
|---|---|---|---|---|---|
| Winner | 1.08 | 1.04 | 1.07 | 1.08 | 1 |
| Top 5 | 5.39 | 5.32 | 5.89 | 6.16 | 6.04 |
| Top 10 | 10.8 | 11.0 | 11.4 | 11.8 | 11.6 |
| Top 20 | 21.7 | 21.5 | 22.1 | 22.2 | 22.4 |

Only players with two-sided quotes are summed, so these sums understate the book; what it costs
to buy every contract at the ask is the real test, below. Executable ladder violations for the
same player (e.g. top-5 bid above top-10 ask) were almost absent at hourly closes: 4 in 44
events, all on longshots (bids 3-4c against 1c asks).

**H1, the one cross-market lead, failed out of sample.** On the first 10 tournaments fetched
(Sep-Nov 2026) the top-N books looked under-priced before R1: buying one contract of every top-5
market at the ask 1 h before R1 returned +0.82 contracts per book after fees (+16 %). It was
pre-registered (`docs/PREREGISTRATION.md`) before the other tournaments were fetched, and on
those 33 events it lost **-34 % (top 5) and -26 % (top 10)**, CIs well below zero. Descriptively,
the cost of the top-5 book fell through 2026 (absurd in the January launch week, ~6-8 from
February to June, ~4.5-5.5 from July on), so the discovery set was the cheapest stretch of the
season. No further slicing of this sample is done; see H1b for a forward test.

## 6. Wave effects (ESPN 2016-2026, single-course stroke-play events)

Rounds 1-2 split into morning and afternoon waves at the largest gap in tee times; only splits with
a gap of at least 2 h and 30+ players per wave (632 event-rounds):

* Mean afternoon minus morning: +0.18 strokes (afternoons slightly harder).
* |afternoon - morning|: median 0.57, 75th percentile 0.97, 90th 1.5, 95th 2.0 strokes.
* SD 0.99 strokes, against about 0.5 expected from sampling noise alone, so the real wave effect
  has an SD of about 0.85 strokes per round.

A 1-2 stroke draw advantage over 36 holes is common, and is worth a lot in win and cut
probabilities. Whether the market prices it before it happens (from forecasts) is a phase-3
question; hourly weather for every event since 2016 is in `data/processed/weather_hourly.parquet`.

## 7. Implications for the plan

0. **Market-only sharpened placebo:** power de-vig then p^k, k fitted on 2025 (k = 1.125 in the
   2026-12-05 run, 1.133 when registered for H3); on 2026 it scores 2.581 vs 2.592 for the plain
   market (`python -m scripts.compare_market v2`): the favourite-longshot bias is visible in
   calibration but worth little in log loss. **The model must beat ~2.58 on 2026.**
1. **Test set:** effectively August 2025 - November 2026 (~55 liquid events), split within it
   for anything fitted on market prices. Model-only work uses ESPN 2010-2024.
2. **Benchmarks on 2026 (39 events):** B0 3.01, market 2.59, sharpened market 2.58; the winner
   simulator v2 2.71 and the blend 2.58 (docs/MODEL.md 3b; `scripts.compare_market v2`,
   2026-12-05).
3. **Most of the money is in round 4 and in contracts above 10c**, where the bias is
   favourites being *under*-priced; the longshot side is overpriced but thin in dollars.
4. **Top-N markets pay ties in full** ("top 10 including ties", no dead-heat reduction), so a fair
   top-10 book sums to about 11.6, top 5 to 6.0 and top 20 to 22.4 (ESPN 2016+). A model has to
   simulate ties explicitly; traders anchored on sportsbook dead-heat prices may misprice them.

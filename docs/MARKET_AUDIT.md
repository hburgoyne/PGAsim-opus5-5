# Phase 0: Kalshi PGA Tour market audit

Data as of 2026-11-28. Reproduce with `python -m scripts.audit_markets` after the fetch / build steps
in `docs/DATA.md` (raw tables in `data/processed/`). Prices are hourly candle closes of the yes
bid / ask, carried forward over hours without a candle; one-sided placeholder quotes (no bid, ask
above 5c) are dropped. Snapshots are causal: tied to ESPN's first tee time of each round.

## Verdict: **GO for modelling**, with a clear bar to beat and no free edge

* **Liquidity is not the constraint it was in F1.** 2026 winner markets traded a median
  **$4.5M per event** (52M contracts) and **$245M over 43 events**; majors $14-41M. Top-N and
  make-cut markets are much thinner (about 1M contracts per event in total).
* **The winner book is tight and close to fair** in 2026 (sum of mids 1.02-1.05 during play,
  1c spreads above 1c), so there is no free overround to harvest. 2025 was much looser
  (sum of mids 1.24-1.31, i.e. overpriced longshots).
* **The market is good:** its time-averaged winner log loss is **18-19 % below the naive
  leaderboard baseline B0** (2.64 vs 3.25 over 72 events; market better in 78 % of events,
  bootstrap CI of the gap 0.40-0.80 nats). This is the bar for the model.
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
| Head-to-head (single-round matchups) | 1,348 | 2,696 | 25M | 2026-02 |
| Golfer round score (over/under) | 76 | 3,137 | 22M | 2026-04 |
| Make cut | 38 | 4,907 | 17M | 2025-04 |
| 3-balls | 1,934 | 5,802 | 11M | 2026-03 |
| Props (eagle, bogey-free, hole-in-one, ...) | 83 | 1,738 | 9M | 2026-02 |
| Hole score | 45 | 2,430 | 3M | 2026-04 |
| Round top 5 / 10 / 20, top 40, winning score, playoff, cut line, margin, 5-balls | small | | < 2M each | 2026 |

Contract counts are not dollars: winner and leader markets trade mostly penny longshots. Dollar
volume is measured only for the winner series so far (section 2). Top-N, make-cut and
head-to-head candles are fetched; round-leader and other candles are not fetched yet (round 1
leader, at 346M contracts, is worth auditing next).

Kalshi golf was thin until the 3M Open in July 2025 (under 5M contracts per event before,
30-50M after). **Usable market history is therefore about 15 months: late 2025 plus 2026.**

## 2. Winner markets: size

| Season | Events | Median contracts | Median $ volume | Total $ volume |
|---|---|---|---|---|
| 2025 | 36 | 2.6M | $0.30M | $72M |
| 2026 | 43 | 52M | $4.5M | $245M |

Largest: Masters 2026 $41M, Masters 2025 $18M, U.S. Open 2026 $18M, PGA Championship 2026 $14M,
Travelers 2026 $13M. Dollar volume = sum over hourly candles of contracts x mean trade price.

Where the dollars trade (both seasons): 53 % at prices of 30c and above, 25 % at 10-30c, 15 % at
3-10c, 7 % below 3c. By phase: **49 % in round 4**, 21 % round 3, 12 % round 2, 9 % round 1,
9 % before the event.

## 3. Book quality

Median over event-hours of the sum across players of bid / mid / ask (a fair book sums to 1):

| Season | Phase | Sum of bids | Sum of mids | Sum of asks |
|---|---|---|---|---|
| 2025 | R1-R4 | 0.65-0.89 | 1.24-1.31 | 1.71-1.86 |
| 2026 | pre-event | 0.76 | 1.09 | 1.46 |
| 2026 | R1 / R2 / R3 / R4 | 0.85 / 0.89 / 0.94 / 0.96 | 1.02 / 1.03 / 1.04 / 1.05 | 1.13 / 1.13 / 1.12 / 1.12 |

Median spread in 2026: 0.2c below 1c (0.1c ticks below 10c since the 2026 tick change), 1c in
every other band (2025: 1-2c, 5c above 30c). Fees: winner and majors series are
`quadratic_with_maker_fees`, all others plain `quadratic`.

## 4. How good is the market

Winner log loss (p floored at 1e-4) at causal snapshots, power de-vig of mids:

| Snapshot | Market (power) | Market (linear) | Uniform | Events | Median p(winner) |
|---|---|---|---|---|---|
| 1 h before R1 | 3.94 | 3.94 | 4.56 | 76 | 1.7 % |
| 1 h before R2 | 3.30 | 3.31 | 4.56 | 75 | 4.5 % |
| 1 h before R3 | 2.51 | 2.54 | 4.34 | 75 | 9.6 % |
| 1 h before R4 | 1.76 | 1.82 | 4.24 | 77 | 18.8 % |
| R4 + 4 h | 1.55 | 1.63 | 4.25 | 77 | 25 % |

Power de-vig beats linear late in the event, when the longshot overround matters most.

Calibration (power de-vigged mids, all snapshots pooled):

| Price band | Snapshots | Mean price | Win rate | Wins |
|---|---|---|---|---|
| < 0.5 % | 24,548 | 0.23 % | 0.10 % | 25 |
| 0.5-1 % | 2,575 | 0.72 % | 0.97 % | 25 |
| 1-2 % | 2,605 | 1.4 % | 1.3 % | 34 |
| 2-5 % | 1,944 | 3.1 % | 2.9 % | 57 |
| 5-10 % | 657 | 6.9 % | 9.0 % | 59 |
| 10-20 % | 390 | 13.5 % | 15.9 % | 62 |
| 20-50 % | 245 | 30 % | 31 % | 76 |
| > 50 % | 57 | 68 % | 74 % | 42 |

**Market vs B0 on hourly snapshots** (B0 = leaderboard logit on strokes behind / sqrt(holes
left), fitted on 2016-2023 only; time-averaged winner log loss, each event equal):

| Season | Events | B0 | Market | Market vs B0 |
|---|---|---|---|---|
| 2025 | 33 | 3.23 | 2.66 | -18 % |
| 2026 | 39 | 3.26 | 2.64 | -19 % |

For scale: on 2016-2023 B0 scores 2.98 and on 2024-2026 3.19 over all events (uniform 4.5).
In F1 the model was -32 % against its best naive baseline; here the market itself is -19 %
against B0, so the skill information the market adds is large.

## 5. Cross-market consistency

Top-N markets pay every tied player in full, so a fair book pays out more than N contracts on
average (ESPN 2016+: top 5 6.0, top 10 11.6, top 20 22.4, make cut ~70). Median sum of mids at
causal snapshots over all 43 tournaments of 2026 with top-N markets:

| Book | Before R1 | Before R2 | Before R3 | Before R4 | Fair |
|---|---|---|---|---|---|
| Winner | 1.05 | 1.03 | 1.05 | 1.07 | 1 |
| Top 5 | 5.38 | 5.31 | 5.84 | 6.12 | 6.04 |
| Top 10 | 10.7 | 10.9 | 11.2 | 11.6 | 11.6 |
| Top 20 | 21.7 | 21.4 | 22.0 | 21.3 | 22.4 |

Only players with two-sided quotes are summed, so these sums understate the book; what it costs
to buy every contract at the ask is the real test, below. Executable ladder violations for the
same player (e.g. top-5 bid above top-10 ask) were almost absent at hourly closes: 4 in 43
events, all on 1-4c longshots.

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

0. **Market-only sharpened placebo:** power de-vig then p^k, k fitted on 2025 (k = 1.13); on
   2026 it scores 2.624 vs 2.635 for the plain market (gain 0.011, CI -0.02 to +0.04): the
   favourite-longshot bias is visible in calibration but worth little in log loss. **The model
   must beat ~2.62 on 2026.**
1. **Test set:** effectively August 2025 - November 2026 (~55 liquid events), split within it
   for anything fitted on market prices. Model-only work uses ESPN 2010-2024.
2. **Benchmarks, in order:** B0 (3.25) < B1 pre-tournament skill < market (2.64) < market-only
   sharpened (2.62) < model.
3. **Most of the money is in round 4 and in contracts above 10c**, where the bias is
   favourites being *under*-priced; the longshot side is overpriced but thin in dollars.
4. **Top-N markets pay ties in full** ("top 10 including ties", no dead-heat reduction), so a fair
   top-10 book sums to about 11.6, top 5 to 6.0 and top 20 to 22.4 (ESPN 2016+). A model has to
   simulate ties explicitly; traders anchored on sportsbook dead-heat prices may misprice them.

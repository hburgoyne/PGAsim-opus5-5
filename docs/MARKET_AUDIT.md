# Phase 0: Kalshi PGA Tour market audit

Data as of 2026-11-28. **Verdict numbers and section 1 re-run after the 2026-11-28 code review**
(The Open matched; the 2025-26 majors back in the snapshots; non-PGA "winner" series such as the
Asian Games and "any LIV golfer" reclassified; duplicate zero-volume Kalshi listings collapsed);
sections 1-2 and the verdict are from that run; the detailed tables in sections 3-7 are from the run before it and move only slightly
(`python -m scripts.audit_markets` prints all of them). (Earlier, the first version
of this audit reported the market 18-19 % ahead of B0, which came from snapshots with a NaN bug
that inflated B0's loss). Reproduce with `python -m scripts.audit_markets` after the fetch / build steps
in `docs/DATA.md` (raw tables in `data/processed/`). Prices are hourly candle closes of the yes
bid / ask, carried forward over hours without a candle; one-sided placeholder quotes (no bid, ask
above 5c) are dropped. Snapshots are causal: tied to ESPN's first tee time of each round.

## Verdict: **GO for modelling**, with a clear bar to beat and no free edge

* **Liquidity is not the constraint it was in F1.** 2026 winner markets traded a median
  **$4.6M per event** (54M contracts) and **$260M over 44 events**; majors $12-41M. Top-N and
  make-cut markets are much thinner (about 1M contracts per event in total).
* **The winner book is tight and close to fair** in 2026 (sum of mids 1.04-1.05 during play,
  1c spreads above 1c), so there is no free overround to harvest. 2025 was much looser
  (sum of mids 1.27-1.33, i.e. overpriced longshots).
* **The market is good:** its time-averaged winner log loss is **8-10 % below the naive
  leaderboard baseline B0** (2.61 / 2.71 vs 2.88 / 2.95 in 2025 / 2026, 80 events; market better
  in 65 % of events, event-bootstrap CI of the gap 0.09-0.43 nats, both printed by
  `scripts.audit_markets`). This is
  the bar for the model.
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
| Winner (`KXPGATOUR` + 2025 majors series) | 88 | 10,066 | 4,340M | 2025-02 |
| Round 1 / 2 / 3 leader | 42 / 39 / 39 | ~4,700 each | 346M / 89M / 51M | 2026-02 |
| Top 20 / 10 / 5 | 45 / 46 / 45 | 5,347 / 5,505 / 5,347 | 66M / 54M / 38M | 2026-01 (top 10: 2025-07, incl. the 2025 Open's top-10 book) |
| Head-to-head (single-round matchups) | 1,349 | 2,698 | 25M | 2026-02 |
| Golfer round score (over/under) | 76 | 3,137 | 22M | 2026-04 |
| Make cut | 38 | 4,906 | 17M | 2025-04 |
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
Travelers 2026 $13M. Dollar volume = sum over hourly candles of contracts x mean trade price.

Where the dollars trade (both seasons): 52 % at prices of 30c and above, 26 % at 10-30c, 15 % at
3-10c, 7 % below 3c. By phase: **49 % in round 4**, 21 % round 3, 12 % round 2, 9 % round 1,
9 % before the event.

## 3. Book quality

Median over event-hours of the sum across players of bid / mid / ask (a fair book sums to 1):

| Season | Phase | Sum of bids | Sum of mids | Sum of asks |
|---|---|---|---|---|
| 2025 | R1-R4 | 0.68-0.91 | 1.27-1.33 | 1.74-1.91 |
| 2026 | pre-event | 0.77 | 1.11 | 1.51 |
| 2026 | R1 / R2 / R3 / R4 | 0.88 / 0.91 / 0.95 / 0.97 | 1.04 / 1.04 / 1.05 / 1.05 | 1.15 / 1.15 / 1.12 / 1.13 |

Median spread in 2026: 0.2c below 1c (0.1c ticks below 10c since the 2026 tick change), 1c in
every other band (2025: 1-2c, 7c above 30c). Fees: winner and majors series are
`quadratic_with_maker_fees`, all others plain `quadratic`.

## 4. How good is the market

Winner log loss (p floored at 1e-4) at causal snapshots, power de-vig of mids:

| Snapshot | Market (power) | Market (linear) | Uniform | Events | Median p(winner) |
|---|---|---|---|---|---|
| 1 h before R1 | 4.00 | 3.99 | 4.58 | 78 | 1.5 % |
| 1 h before R2 | 3.32 | 3.34 | 4.58 | 77 | 4.5 % |
| 1 h before R3 | 2.53 | 2.57 | 4.36 | 77 | 9.5 % |
| 1 h before R4 | 1.78 | 1.84 | 4.26 | 79 | 18.6 % |
| R4 + 4 h | 1.56 | 1.64 | 4.25 | 80 | 24 % |

Power de-vig beats linear late in the event, when the longshot overround matters most.

Calibration (power de-vigged mids, all snapshots pooled):

| Price band | Snapshots | Mean price | Win rate | Wins |
|---|---|---|---|---|
| < 0.5 % | 25,865 | 0.22 % | 0.10 % | 26 |
| 0.5-1 % | 2,729 | 0.72 % | 0.95 % | 26 |
| 1-2 % | 2,671 | 1.4 % | 1.4 % | 36 |
| 2-5 % | 1,996 | 3.1 % | 3.1 % | 62 |
| 5-10 % | 662 | 6.9 % | 8.5 % | 56 |
| 10-20 % | 403 | 13.4 % | 16.6 % | 67 |
| 20-50 % | 259 | 30 % | 29 % | 75 |
| > 50 % | 58 | 68 % | 74 % | 43 |

**Market vs B0 on hourly snapshots** (B0 = leaderboard logit on strokes behind / sqrt(holes
left), fitted on 2016-2023 only; time-averaged winner log loss, each event equal):

| Season | Events | B0 | Market | Market vs B0 |
|---|---|---|---|---|
| 2025 | 34 | 2.93 | 2.68 | -8.5 % |
| 2026 | 39 | 2.96 | 2.66 | -10.2 % |

For scale: B0 scores 2.98 on 2016-2023 and 2.95 on 2024-2026 over all events (uniform 4.5). In
F1 the model was -32 % against its best naive baseline; here the market is -8 to -10 % against
B0. Golf has far more noise per event than F1, so naive baselines are relatively stronger.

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

0. **Market-only sharpened placebo:** power de-vig then p^k, k fitted on 2025 (k = 1.11 in the
   current run, 1.13 when first registered); on 2026 it scores 2.650 vs 2.659 for the plain market
   (`python -m scripts.compare_market v2`): the favourite-longshot bias is visible in calibration
   but worth little in log loss. **The model must beat ~2.65 on 2026.**
1. **Test set:** effectively August 2025 - November 2026 (~55 liquid events), split within it
   for anything fitted on market prices. Model-only work uses ESPN 2010-2024.
2. **Benchmarks on 2026 (39 events):** B0 2.96, B1 pre-tournament skill only 4.03 (it ignores
   the scores), market 2.66, sharpened market 2.65; the winner simulator v2 2.67 and the blend
   2.59 (docs/MODEL.md 3b).
3. **Most of the money is in round 4 and in contracts above 10c**, where the bias is
   favourites being *under*-priced; the longshot side is overpriced but thin in dollars.
4. **Top-N markets pay ties in full** ("top 10 including ties", no dead-heat reduction), so a fair
   top-10 book sums to about 11.6, top 5 to 6.0 and top 20 to 22.4 (ESPN 2016+). A model has to
   simulate ties explicitly; traders anchored on sportsbook dead-heat prices may misprice them.

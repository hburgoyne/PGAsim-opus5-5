# PGA Tour live win-probability model and prediction-market experiment: project brief

Starting document for this repo. It explains what was built and learned in the sister F1 project
(`hburgoyne/f1sim-opus5-5`, see its `docs/CONCLUSIONS.md`) and how to apply it to PGA Tour golf.
Sections 1-4 are the original plan (2026-11-28, before any code); section 5 records the user's
decisions, section 6 corrections found in review, and the phase table in section 4 has the status
of each phase. For the current state start with `README.md` and `CLAUDE.md`.

---

## 1. The F1 experiment in one page

**Goal:** from the live race state, give every driver's win probability (plus what-if scenarios) in a
trading-style UI, and find out whether that beats the Kalshi prediction market by enough to trade.

**What was built**
| Piece | F1 implementation |
|---|---|
| Data | OpenF1 (laps, stints, pits, race control, weather; 2023+) + Jolpica/Ergast (results, grid, qualifying back to 2014), cached raw, rebuilt into a causal lap-by-lap race state. |
| Pre-race prior | Recency-weighted Plackett-Luce driver + team ratings, qualifying gap, recent team pace. |
| In-race model | Monte Carlo simulator of the rest of the race (pace posterior updated from clean laps, tyre wear, pit strategy, safety cars / red flags, rain, retirements, overtaking difficulty); thousands of completions per update. |
| Calibration | A small stacking logit combining the simulator with a "current order" baseline, refitted walk-forward. |
| Scenarios | Same simulation with one event forced (safety car next lap, rain, driver pits now, leader retires). |
| Live engine | Official F1 timing feed (SignalR), event-triggered updates in ~0.4 s, scenarios in ~1.2 s, fallback source, recording + replay. |
| UI | Static web page: standings, win-probability chart over time, scenarios, baselines; replay of all test races and a live mode. |
| Market tooling | Kalshi fetcher (events, 1-minute candles), edge analysis, full position-lifecycle trading backtester. |

**How it was evaluated**
* **Metric agreed up front:** time-averaged winner log loss (every lap snapshot of a race weighted
  equally, every race weighted equally), plus calibration error and a per-phase check. Targets were set
  against simple baselines (current order; pre-race strength).
* **Strict walk-forward and causality:** each prediction uses only information that existed at that
  moment, and everything is fitted only on earlier races. Model decisions were made on 2023-24 ("dev")
  and the 2025-26 test set was scored once per version.
* **Nine rounds of independent code review** (physics, data bugs, live-vs-backtest leakage,
  performance), each finding verified, then fixed or rejected with evidence.

**Results**
* Accuracy: **-32 % log loss vs the best baseline** on 45 held-out races, well calibrated.
* Monetization: **no edge.** Read properly (power de-vig plus phase-dependent sharpening), Kalshi's
  price was as good as model + market. The best strategy made +0.55 % per race (CI -1.2..+2.1 %)
  against a +1.5 % target. The market's one inefficiency (underconfident favourites) had faded by 2026.
  Capacity was tiny: F1 markets trade ~1.5-4 M contracts per race, and the edge disappeared by a $10k
  bankroll.

**Lessons to carry over (most important first)**
1. **Audit the market before modelling.** Liquidity, spread, overround, history and capacity cap the
   upside regardless of model quality. In F1 this was learned last; here it is phase 0.
2. **The baseline to beat is the properly read market**, not naive baselines. Use a power (or Shin)
   de-vig: the penny-longshot overround distorts linear normalisation badly, and golf has ~150
   outcomes, so it will be much worse.
3. **Fit with log loss, judge with P&L.** Never grid-search trading knobs on P&L over a few dozen
   events. Pre-register each strategy round.
4. **Run placebos every time:** trading on the market's own price must come out at ~0; also run a
   no-model market-only signal and a stale (lagged) model.
5. **Simulate execution honestly:** decide only on quotes visible at the time; alerts become limit
   orders that fill only at or better than the limit after a reaction delay; charge fees exactly as
   the venue does (Kalshi rounds fees once per order, not per contract).
6. **Reconcile the trading books** (cash + positions must equal the payoff ledger). A bookkeeping bug
   once showed a fake +3.3 % per race.
7. **Causality traps live in the data feeds:** records timestamped later than they became visible,
   wrong labels, and live feeds behaving differently from historical ones. Any feature needs the same
   rule live and in backtests.
8. **Independent events are the unit:** confidence intervals come from resampling whole events. Work
   out the detectable edge from the sample size before setting targets.
9. **Long live runs need an always-on machine:** the cloud session kills background processes when
   idle.

---

## 2. Why golf is worth trying (and why to be skeptical)

**Reasons for optimism**
* **Liquidity.** Kalshi's PGA Tour winner series `KXPGATOUR` (83 events listed as of 2026-11-28, fee
  type `quadratic_with_maker_fees`) traded about **20-47 M contracts per regular event** (RSM Classic
  2026 47 M, Austin Championship 40 M, Mexico Open 34 M), roughly 10x an F1 race. Capacity, which
  killed F1, may be far less binding.
* **Many related markets** on Kalshi: top 5 / 10 / 20 / 40 finish (`KXPGATOP5`, `KXPGATOP10`,
  `KXPGATOP20`, `KXPGATOP40`), head-to-head matchups (`KXPGAH2H`, many per event), 3-balls, round
  leaders (`KXPGAR1LEAD`..`KXPGAR3LEAD`), round top 5 / 10, make cut, cut line, winning score, win
  margin, playoff. A single simulator prices all of them consistently. **Cross-market inconsistencies**
  (for example a player's win, top-5 and top-10 prices implying an impossible distribution) can be
  checked without any skill edge.
* **Slow information and long events.** Four days, ~150 players, players on different holes at once,
  and overnight gaps. Tee-time waves (morning vs afternoon draw) and weather forecasts feed into prices
  in ways a market of 150 mostly-longshot contracts may handle sloppily.
* **The domain is well suited to simulation:** scores are additive, hole by hole, with well-studied
  variance (a tour pro's round-to-round SD is roughly 2.7-3 strokes).

**Reasons for skepticism**
* **Strong public models exist.** DataGolf (paid) publishes pre-tournament and live win/top-N/cut
  probabilities from strokes-gained models, and sharp bettors use them. The market may already be
  efficient for the main outcomes, like F1 turned out to be.
* **The favourite-longshot bias plus fees** on 150 penny contracts is a trap, as F1 showed. Most of the
  apparent "edges" will be in contracts priced at 1-3 c.
* Events per season: ~45 PGA Tour events. That is better than F1's ~24, but still small for proving
  edges.

---

## 3. Applying each element to golf

### 3.1 Prediction target and snapshot
* **Outputs:** win probability for every player still in the event; also top 5/10/20, make cut,
  round leader and head-to-head, so all Kalshi markets can be priced.
* **Snapshot:** play is asynchronous, so use **time-based snapshots** (e.g. every 10 minutes of play,
  plus the end of each round) instead of F1's "end of lap". Overnight, one snapshot per tee-time
  update and weather forecast refresh. The state at a snapshot = each player's score, holes completed
  ("thru"), current round, tee time / wave for remaining rounds, cut status.
* **Scoring:** time-averaged winner log loss, each event weighted equally. Floor p at 1e-3 with 150
  players (renormalise after the floor), as in F1. Report by phase: pre-tournament, rounds 1-2,
  round 3, round 4. Calibration error over all player-snapshot probabilities.

### 3.2 Data (verify access and terms in phase 0)
| Source | What | Notes |
|---|---|---|
| ESPN public JSON API (unofficial) | Leaderboards, round and hole scores, tee times, live and historical | Free and widely used; verify hole-level depth and historical range. |
| PGA Tour website data feeds | Shot-level ShotLink data, strokes gained, live leaderboard | Unofficial endpoints; check terms of use before relying on them. |
| DataGolf API (paid) | Historical round-level strokes gained, field lists, skill ratings, pre-tournament and live predictions, betting odds archive | Best data source and **the external benchmark to beat**. Decide early whether to subscribe. |
| Open-Meteo (free) | Historical and forecast hourly wind, rain, temperature by course coordinates | Needed for wave and weather effects. |
| Kalshi public API | Events, markets, 1-minute candles, order books | Reuse the F1 fetcher; settled markets are under `/historical/*`. |
| OWGR / results archives | Long-run results for priors | Fallback if strokes-gained history is thin. |

As in F1: cache all raw data in the repo, and build processed state with a script.

### 3.3 Pre-tournament prior (the analogue of F1 ratings + qualifying)
* **Player skill = strokes gained per round** relative to the field, from a recency-weighted Bayesian
  model over each player's past rounds, adjusted for field strength and course difficulty. Use the
  strokes-gained categories (off the tee, approach, around the green, putting) where available:
  they have different predictive stability (putting is the noisiest).
* **Course fit:** course length, rough and green type interacting with the player's category profile,
  and course history. These effects are small and easily overfitted, so test them on dev only.
* **Player-specific variance** (some players are more volatile, which matters a lot for win and
  longshot probabilities).
* **Form, injury and layoffs** via the recency weights, not ad hoc.

### 3.4 In-tournament model (the analogue of the F1 race simulator)
Monte Carlo simulation of every remaining hole for every player:
* **Hole scores:** each hole's scoring distribution (eagle/birdie/par/bogey/double+), shifted by the
  player's skill (posterior updated with today's play, shrunk heavily, because hot hands are weak in
  golf), by round-specific course conditions, and by hole difficulty learned from the field so far.
* **Shared shocks:** wind and weather by **tee-time wave**, so morning and afternoon players are
  correlated with each other. This is the golf analogue of F1 safety cars and rain, and the most
  likely source of market mispricing.
* **Rules:** cut after 36 holes (PGA Tour: top 65 and ties; some events have no cut), round-3 and 4
  re-pairing by score, **sudden-death playoffs** for ties. Also withdrawals and disqualifications.
* **Scenarios** (the UI's what-ifs): "player birdies / bogeys the next hole", "wind picks up for the
  afternoon wave", "leader doubles 18", "player makes / misses the cut", "weather delay pushes play to
  Monday".
* **Calibration layer:** stack the simulator against a "current leaderboard" baseline, refitted
  walk-forward, as in F1.
* Compute budget: 150 players x up to 72 holes x ~5-10k sims must update within seconds. Vectorise
  over sims (numpy) from day one.

### 3.5 Baselines and targets
* **B0, current leaderboard:** logit on strokes behind the leader x holes remaining.
* **B1, pre-tournament skill only.**
* **M, the market:** Kalshi winner prices with a power de-vig (and phase-dependent sharpening fitted
  on dev). **This is the one that matters for monetization.**
* **DG, DataGolf live model** (if subscribed), as an external benchmark.
* As in F1, agree the metric and targets **before** looking at test results. Dev = earlier seasons;
  test = the seasons that have Kalshi data, scored rarely.

### 3.6 Monetization
Reuse the F1 trading protocol (`f1sim/markets/strategy.py` and `docs/TRADING_METRIC.md` in the F1
repo) almost unchanged:
* **Metric:** log bankroll growth per event, G = mean ln(1 + R_event), fresh bankroll per event,
  quarter-Kelly multi-outcome sizing that accounts for holdings, at most 50 % deployed.
* **Execution:** decide on visible quotes; each alert becomes a limit order filling after a reaction
  delay only at or better than the limit; Kalshi per-order fees (check each series' fee type: some
  golf series have maker fees, most are plain `quadratic`).
* **Protocol:** signals fitted by log loss only; pre-registered rounds; placebos (market-on-itself,
  market-only sharpened, lagged model); resample whole events for CIs; positive in each season; top
  events not dominating profit.
* **Where to look for edges, in order of plausibility:**
  1. **Cross-market consistency:** win vs top-5/10/20 vs head-to-head vs make-cut prices for the
     same player. This needs no skill edge, only a coherent joint distribution.
  2. **Wave and weather timing:** repricing when forecasts change, and before or after the draw
     plays out.
  3. **Overnight and between-round repricing**, versus the model's view of the remaining holes.
  4. **Head-to-head and 3-ball markets:** two-player probabilities are less affected by longshot
     bias and fee minimums than 150-way winner markets.
  5. Outright winner markets, the most efficient and most longshot-dominated.
* **Kill criterion (set in advance):** if after the market audit and one honest strategy round the
  best signal does not beat the market-only placebo on log loss, stop, as for F1.

### 3.7 UI (adapted from the F1 UI)
* **Leaderboard** with live win / top-10 / make-cut probabilities, change since the last snapshot,
  score, thru, today's round, wave, and hole-by-hole scorecard on click.
* **Probability-over-time chart** for selected players (the F1 chart, with time instead of laps).
* **Scenario panel** (what-ifs from 3.4).
* **Market panel:** Kalshi bid/ask next to the model for each market type, with edge after fees.
* **Alerts**, the end goal from F1: "BUY X YES at <= 23 c (size n)" when a pre-registered rule fires,
  then **while holding, a SELL alert** with a limit when the edge flips or the position should be cut.
  A paper-trading ledger in the UI records every alert, fill price, and P&L.
* Static site + JSON data contract (as in F1 `docs/UI_DATA.md`), replay mode for every past event,
  live mode polling the engine.

### 3.8 Live infrastructure
* Events run Thursday-Sunday, ~10-11 hours of play per day, so the live engine and recorders must run
  on an **always-on machine** (the user's computer via Remote Control, or a small server), not a cloud
  session.
* Record raw live leaderboard / hole data **and Kalshi order books** together from the first live
  event onward. These recordings are the only clean out-of-sample test set.
* Fallback data source, restart safety, replay from recordings: copy the F1 engine's patterns.

---

## 4. Suggested phases, each ending in a decision

| Phase | Work | Decision at the end | Status (2026-11-28) |
|---|---|---|---|
| **0. Market audit** (1 session) | Fetch all Kalshi golf series history: events, candle coverage, spreads, overround, volume by price band and by tournament day; check top-N/H2H depth; pricing consistency across market types; data-source access (ESPN, PGA Tour, DataGolf, weather). | Is there enough liquidity and history? Any obvious cross-market inconsistencies? Subscribe to DataGolf or not? **Go / no-go.** | **Done: go** (docs/MARKET_AUDIT.md). No DataGolf subscription. The one cross-market lead (H1) failed out of sample. |
| **1. Data + baselines** | Historical rounds/holes, tee times, weather; causal snapshot builder; B0, B1, market baseline. | Agree the accuracy metric and targets. | **Done.** ESPN all four tours, OWGR, weather, hourly causal snapshots, B0 / B1, market and sharpened-market baselines (docs/DATA.md, docs/ARCHITECTURE.md). |
| **2. Model** | Skill prior, hole simulator, waves, cut, playoff, stacking; review rounds. | Beats the market baseline on log loss on dev? If not, stop or change approach. | **Done (v2).** Winner simulator about level with Kalshi (blend +0.07 nats, not significant vs placebo); round-leader blend beats the sharpened market out of sample (docs/MODEL.md). No independent review rounds yet. |
| **3. Strategy** | Port the F1 backtester; pre-registered rounds; placebos; cross-market consistency strategy. | Agree trading metric and target; pass the gates or stop. | **Done: no pass.** H2 round leaders +1.4-1.9 % per round, CI includes 0; H3/H3b winner failed (docs/PREREGISTRATION.md). Forward test H2b registered. |
| **4. UI + live** | Leaderboard UI, live engine, recorders, buy/sell alerts, paper-trading ledger. | Paper-trade N live events before any real money. | **Built, not yet run live** (docs/LIVE.md). First live event: Hero World Challenge, 2026-12-03. |

## 5. Decisions (2026-11-28)
1. **DataGolf:** no paid API for now ($30/month). Use only what its public pages embed without a
   login (current-week pre-tournament predictions and skill ratings), snapshotted weekly by
   `scripts/snapshot_datagolf.py` into the git-ignored `data/raw/datagolf/`. DataGolf's terms allow
   personal, non-commercial use and forbid redistribution, and this repository is public, so that
   data is never committed. Its history (rounds, archived predictions, odds) is behind the paywall
   and is not scraped. Revisit the subscription if the model gets to the stage where DataGolf's
   archived predictions are needed as a benchmark.
2. **Main data source: ESPN** (hole-by-hole for every player since at least 2010, tee times,
   statuses, courses). Weather from Open-Meteo, prices from Kalshi. See `docs/DATA.md`.
3. **PGA Tour only.**
4. **Machines:** all building, backtesting, looping and the historical (replay) UI on the cloud
   session; live runs and recorders on the user's local machine.
5. **Markets:** all PGA Tour market types (winner, top-N, make cut, matchups, round leaders, ...).

## 6. Corrections to this brief found in review
* **Probability floor:** 1e-3 is too high with ~150 players (it injects ~0.15 of mass before
  renormalising). Use 1e-4.
* **Dev/test split for the market:** Kalshi golf only starts in 2025 and is thin until July 2025, so
  anything fitted on market prices (sharpening, de-vig exponent, trading rules) has to be split
  *within* the Kalshi seasons, not against pre-Kalshi "dev" seasons. Model-only work (skill prior,
  simulator) still uses 2010-2024 as dev.
* **ESPN has no per-hole timestamps**, only round tee times. Time-based snapshots of historical
  events need estimated hole completion times (tee time + pace), which is a causality risk to
  validate against live recordings. Start recording live events early.
* **Cut rules vary** by event and season (36- or 54-hole cuts, no-cut events, majors); read them
  per event, do not hard-code "top 65 and ties".
* **The market may simply track DataGolf.** If so, the model has to beat DataGolf, not just the
  market; add a DataGolf signal (from the weekly snapshots) as an extra placebo once available.

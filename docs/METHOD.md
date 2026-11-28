# Working method: metric-first loops

This repo is run the way the sister F1 project was (`hburgoyne/f1sim-opus5-5`, `docs/METHOD.md`): as a
sequence of **loops**. Each loop is anchored on a **metric and a target agreed with the user before any
work starts**, and each ends on a **stop rule** written down in advance. There are three loops:
modelling, code review and monetization. Every new session should read this document first, after
the README.

## 0. The pattern (applies to every loop)
1. **Define the prediction:** the unit, its timing, and exactly what may be known at that moment.
2. **Propose a metric, a target and an evaluation protocol, and agree them with the user.** Do this
   before building and before looking at any test result. Write them into a doc in the repo
   (`docs/METRIC.md`, later `docs/TRADING_METRIC.md`), together with the baselines the target is
   measured against. Changing a target later is the user's call and gets recorded with the date and
   the reason.
3. **Build the baselines first**, then the model. Measure everything with one shared evaluation
   harness, plus a fast dev-only evaluator for iteration.
4. **Loop:** make one change, evaluate it on dev, then keep it or revert it based on the evidence, and
   log the result. Number the versions (v1, v2, ...) and record every test score. Look at the held-out
   test set rarely (once per version), count the looks, and never use it to choose between ideas.
5. **Stop** when one of these holds:
   * the target is met;
   * rounds stop moving the metric materially;
   * the target is shown to be unreachable.

   Record the outcome either way: a negative result is a result. When the target is met, ask the user
   whether to set a stretch target or move on. Don't keep tuning against a held-out set that has been
   looked at many times.
6. **Coordinate subagents:** fan out independent work (data sources, ablations, reviews) to subagents
   in parallel. The main session verifies their claims before acting on them.

## 1. Modelling loop (accuracy)
**To agree with the user in phase 1 (proposed defaults, see PROJECT_BRIEF section 3.1 / 3.5):**
* **Prediction:** each player's win probability at each time-based snapshot (pre-tournament, during
  play, end of each round). Also top-N, make-cut and head-to-head, from the same simulation.
* **Metric:** time-averaged winner log loss, with each event weighted equally. This is a proper
  scoring rule that rewards calibrated long shots, which is what matters against a market. Alongside
  it: ECE, and log loss by phase (pre / R1-2 / R3 / R4). Add top-N and make-cut log loss if those
  markets are in scope.
* **Protocol:** strict walk-forward and causality. Dev = earlier seasons. Test = the seasons with
  Kalshi data, scored once per version.
* **Baselines:**
  * B0: current leaderboard;
  * B1: pre-tournament skill;
  * **M: the market, read properly** (power or Shin de-vig plus phase sharpening, fitted out of
    sample);
  * DG: DataGolf, if subscribed.
* **Target:** two tiers.
  * A sanity tier versus B0/B1 (F1 used ≥ 20 % better than the best baseline, ECE ≤ 2.5 %, never
    worse than B0 in any phase).
  * **A monetization-relevant tier versus M**: model + market must beat the market alone on dev log
    loss with a confidence interval excluding 0, resampling whole events. In F1 only the first tier
    was set up front, and the second one is what decided the project.

**How to run it:**
* Data pipeline → causal snapshot builder → baselines → simulator → stacking layer.
* Judge every idea on dev with an ablation: switch it on and off on the same snapshots with the same
  random numbers.
* Revert ideas that hurt dev, even ones that are "physically right", and log them as rejected with
  the evidence.
* After each version, log in the results table: dev and test scores, by phase, versus each baseline,
  **including M**.

## 2. Review loop (correctness, leakage, live parity)
* Each round, launch parallel, **reduced-context, read-only reviewer subagents**, one per area:
  * physics/modelling assumptions;
  * data-pipeline bugs;
  * historical-vs-live mismatches and look-ahead;
  * performance.
* Reviewers must back each claim with a small experiment. They read `docs/REVIEW.md` first, so that
  settled items are not raised again without new evidence.
* For every finding: verify it, then **fix it or reject it with evidence**. Then rebuild the data,
  re-run the dev and test metrics, and record the round in `docs/REVIEW.md` as finding / disposition /
  result.
* Later rounds review only the code changed in the previous round (regression checks), pinned to a
  commit.
* **Stop rule:** raise the severity bar once rounds stop moving the metric. F1 closed after 9 rounds,
  when rounds 6-9 moved test log loss by < 0.001. After closure, act only on findings with a material
  effect on front-runners' probabilities, or on live-path failures.
* In golf the main leakage risks are:
  * hole scores or tee times that were revised after the fact;
  * withdrawals dated later than when they became known;
  * weather actuals used where only the forecast was known;
  * live leaderboard behaviour that differs from historical archives.

## 3. Monetization loop (Kalshi)
**Phase 0 comes before any modelling.** Audit the market's liquidity, spread, overround, history and
capacity by price band and market type, and agree a go / no-go with the user.

### 3.0 Order of work (learned the hard way in F1; see the F1 `docs/METHOD.md` section 3)
F1's monetization loop was short. Most of it was spent making the backtester trustworthy, and the
answer ("no edge") was available from a cheap log-loss check before any trading simulation. Run it in
this order, and don't start a step until the previous one passes:

1. **Market audit** (phase 0, above).
2. **Information gate, on log loss only.** Read the market properly: power or Shin de-vig, plus
   phase-dependent sharpening fitted out of sample. Golf's ~150-way overround will be much larger than
   F1's 1.085, so test both de-vig methods. Then ask whether model + market beats the
   **market-only sharpened** baseline, resampling whole events. If the CI includes 0, the model has
   no information to sell. Stop, or change the model, before building any strategy. In F1 this check
   (0.446 vs 0.450) settled the project.
3. **Agree the trading metric and gates before the first P&L number.** Derive the target from a power
   calculation, not a wish: run any reasonable strategy once, take the SD of a per-event return,
   divide by sqrt(number of events), and the detectable edge is ~1.5-2 SE. (F1: SD 6.4 %, 44 races ->
   SE 1.0 % -> target +1.5 % per race.) Golf has more events but fat-tailed outcomes, so compute it
   rather than copying F1's figure.
4. **Validate the harness.** Each of these must pass before any strategy number is taken seriously:
   * **null placebo ≈ 0:** trading on the market's own (de-vigged) price, separately for each market
     type (winner, top-N, H2H, make-cut);
   * **books reconcile on every event:** cash + positions = payoff ledger, as an assertion in the code.
     Cross-market strategies need one ledger over the joint outcome (finishing positions), not one per
     series;
   * **fees verified** from the venue's API (`/series/{ticker}` `fee_type`) and docs: per-order
     rounding, maker vs taker, per series;
   * **causal quotes:** the decision uses only candles or order-book states already closed or seen;
   * **execution can't fill at a worse price than the alert:** a limit at the alert price, filled only
     at or better than that after the reaction delay. Paying "whatever the price is after the delay"
     cost F1's null placebo 5 % per race;
   * **read the trade log of the worst event** before trusting the aggregates.

   During this step, results swing for harness reasons alone (F1: -4.2 % -> -2.2 % -> +3.3 % -> +0.55 %
   per race). **Treat any big improvement as a bug until a placebo and a reconciliation say
   otherwise.** F1's +3.3 % was a bookkeeping bug.
5. **Pre-registered strategy rounds** (one candidate each, at most ~4), with placebos and sensitivity
   sweeps used as plateau checks only.
6. **Live paper trading** on new events, which is the only clean test once the history has been
   examined.

**Anti-patterns from F1's first, ad-hoc phase (don't repeat them):**
* ROI per dollar staked as the metric. It rewards trading less and ignores sizing and variance. Use
  log growth per event.
* A 72-combination rule grid chosen by P&L on one season. It scored -1.1 % on the next.
* Segment pockets found by slicing P&L over all events ("favourites mid/late +15-27 %"). Once seen,
  they can only be tested on future events.
* Comparing the model with linearly normalised mids. The overround deflated favourites by ~8 %, and
  produced a false "model beats market" finding.
* Charging a minimum fee per contract instead of per order. This made longshots look hopeless for
  the wrong reason.

**To agree with the user before the first strategy round** (`docs/TRADING_METRIC.md`; port the F1
version):
* **Metric:** log bankroll growth per event, G = mean ln(1 + R_event). Use a fresh bankroll per event,
  quarter-Kelly multi-outcome sizing that accounts for current holdings, and at most 50 % of the
  bankroll deployed.
* **Fixed simulation conditions for every strategy:**
  * decide only on quotes visible at that moment (the de-vigged market);
  * each alert becomes a limit order at the alert price, after a reaction delay;
  * fees exactly as Kalshi charges them, per order and per series fee type;
  * volume and capacity caps.
* **Protocol:**
  * leave-one-event-out, plus a season-to-season walk-forward;
  * **pre-register one candidate per round**, for at most ~4 rounds;
  * **run placebos every round**: market on itself ≈ 0, a market-only sharpened signal, and a lagged
    model;
  * fit signals by log loss and judge them by P&L. Never grid-search on P&L.
  * reconcile the books (cash + positions = payoff ledger).
* **Gates** (F1 values; re-agree them for golf after computing the detectable edge from the number of
  events):
  * G ≥ +1.5 % per event, with P(G ≤ 0) ≤ 5 %;
  * positive in each season;
  * not driven by the top 2 events;
  * beats the market-only placebo.

  Passing the gates leads to **live paper trading** on new events before any real money.
* **Stop rule:** stop, and write up the conclusion, if after the audit and one honest strategy round
  the best signal does not beat the market-only placebo on log loss. The same applies if the gates
  are shown to be unreachable at the available sample size. F1 ended at round 0 this way: read
  properly, the market was as good as model + market (0.446 vs 0.450).

## 4. Record keeping (so any session can pick up)
* `docs/METRIC.md`: agreed accuracy metric, targets and baselines (dated).
* `docs/TRADING_METRIC.md`: agreed trading metric, gates, protocol, and the result of each round.
* `docs/REVIEW.md`: each review round, with fixes and **rejected ideas with evidence**.
* README results table: one row per version, with dev/test scores versus every baseline, including
  the market.
* `docs/HANDOFF.md`: current state, hard-won rules, how to reproduce, next steps. Update it before a
  session's context runs out.
* `docs/CONCLUSIONS.md`: written when a loop ends, whether positive or negative.

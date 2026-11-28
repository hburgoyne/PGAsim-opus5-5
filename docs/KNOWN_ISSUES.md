# Known issues and review notes

Written for reviewers without the history of the project. Each item says where it lives, what it
affects and its status. "Open" items are candidates for fixes; "accepted" items are known
limitations documented in the results. Fixed items are kept for one round so reviewers know they
were found deliberately.

## Data and matching

1. **Player-name matching differs between old analyses and the live engine** (open, medium).
   `pgasim/names.py` (`match`) handles nicknames, Nordic letters, suffixes and initials and is used
   by `pgasim/live/feed.py` (live engine and UI playback). The older analysis scripts use exact
   normalised keys: `_key` in `scripts/audit_markets.py` (also imported by
   `scripts/compare_round_leader.py`, `scripts/backtest_winner.py`) and `name_key` in
   `pgasim/live/feed.py`. With exact keys ~4 % of Kalshi markets are unmatched (about 1,160
   player-events). Those scripts mitigate it by excluding event(-round)s whose winner/leader is
   unmatched (`winner_quoted > 0.9`, leader-matched filter), so their results are on a smaller
   sample, not biased by false edges. Re-running the market comparisons and H2/H3 with
   `pgasim.names.match` is outstanding; the pre-registered rules would not change.
2. **Unquoted players distort de-vigged prices** (mitigated). If a contender has no Kalshi quote,
   de-vigging over the others inflates them. The live engine refuses to trade a market while
   unquoted alive players hold > 3 % of the model probability (`MAX_UNMATCHED` in
   `pgasim/live/engine.py`). The backtests (`scripts/backtest_round_leader.py`,
   `scripts/backtest_winner.py`) do **not** have this guard; they rely on the leader/winner filters
   above.
3. **Historical round-leader / top-N candles exist only for markets with > 100 contracts traded**
   (accepted; `MIN_VOLUME` in `scripts/fetch_kalshi.py`). Replays therefore lack quotes for thin
   markets, and the engine's 3 % guard often blocks R3 trading in replays. Live recordings capture
   every market.
4. **`match_events` (date + name tokens) is only reliable for winner markets** (fixed for the
   round-leader work). Round-leader markets settle on Thursday-Saturday and were sometimes matched
   to the previous week's event. All round-market code now maps through the winner market's
   tournament code (`compare_round_leader.py`, `HistoricalFeed._markets`). Any new code mapping
   non-winner Kalshi events to ESPN must do the same.
5. **ESPN has no per-hole timestamps** (accepted, the largest causality risk). Historical hole
   completion times are estimated (`pgasim/data/snapshots.py`, `hole_times`: tee time + 14-17.5 min
   per hole by group size, monotone per player). Weather suspensions are invisible, so around
   delays the historical "state at t" can include holes not yet played. Checks so far: lead-lag of
   hourly market vs model changes (market leads slightly, i.e. estimates are not early;
   docs/MODEL.md 3, 3c). `scripts/eval_round_leader.py` uses a cruder 16.7 min/hole for its
   conditions estimate. Live recordings have observed times and are the real test (H2b).
6. **ESPN does not label withdrawals / DQs** (accepted). `alive_at` infers a WD 30 min after a
   player's last hole when he has fewer holes than expected. Live uses ESPN status strings.
7. **Multi-course events** (Pebble Beach, AmEx) use one difficulty per round (ESPN has no course
   per player-round) (accepted, adds noise to ratings for those events).
8. **Cut rule is hard-coded** (`cut_rule` in `pgasim/models/sim.py`): top 70 and ties before 2020,
   65 after; majors by name; the pre-2020 Masters 10-shot rule and the old MDF rule are ignored
   (accepted, small effect on winner probabilities; matters for make-cut markets).
9. **Early-season ESPN cut fields are unreliable** before ~2016 (`cut_round`, `cut_count` in
   `events`); code derives the cut from player statuses instead.

## Models

10. **The market keeps a ~0.15-nat pre-tournament edge** over the ratings (docs/MODEL.md 3b); the
    ratings have no strokes-gained categories, course fit or news. Not a bug; the main modelling
    gap.
11. **`tune_win` result not adopted** (round SD 2.61 instead of 2.8, +0.006 nats pre-tournament);
    adopting it changes in-play behaviour and needs a full re-evaluation.
12. **Kelly sizing assumes exactly one winner** (`kelly_targets` in `pgasim/markets/backtest.py`)
    while round-leader markets pay dead heats 1/N (accepted; ties are a minority of outcomes).
13. **`Book.cost` on sells subtracts sale proceeds, not cost basis** (open, minor). Only the
    deployment cap uses it.
14. **The winner simulator ignores withdrawals and front/back-nine difficulty** (accepted).
15. **Weather data is fetched but unused** (`weather_hourly`); waves use observed scoring only.

## Backtests and evaluation

16. **Fills are modelled from hourly candles** (accepted): a limit fills if the next hour's candle
    trades through it, for at most 25 % of that hour's volume, at the limit. No queue position or
    depth; taker fee on every fill (resting fills on `quadratic` series would be fee-free).
    `HistoricalFeed.fillable` uses only the first candle after the order (an hour with no candle
    means no change and no fill: conservative).
17. **The "market on itself" placebo is not zero for winner markets** (accepted, documented in
    PREREGISTRATION H3): the power de-vig moves probability to favourites, which harvests the
    favourite-longshot bias.
18. **The 2026 test half of the winner comparison was looked at for a few blend weights before the
    weight was fitted on 2025** (disclosed in MODEL.md 3).
19. **Replays (data/playback, UI season chart) include the fit half of 2026**; only the test half
    is out of sample.
20. **Outputs from earlier model versions are kept for the docs' history**:
    `sim_v1_probs_2025_2026.parquet` (v1 ratings), `round_leader_2023_2023.parquet`. Current code
    reproduces v2 (`eval_sim` defaults), not v1. `hole_tables.pkl` was fitted with v1 ratings;
    `python -m scripts.fit_hole_tables` refits it.

## Live system

21. **Untested on a live event** (open). The live path was tested on synthetic recordings built
    from a past event (correct parsing, simulation, trading and settlement), and the recorder was
    run once against the real APIs before the Hero World Challenge (no Kalshi markets listed yet).
22. **Recorder picks the first ESPN event "in" progress** (`Recorder.current_event`); in
    opposite-field weeks that is whichever ESPN lists first (usually the main event). Kalshi events
    are found by name-token overlap (`find_kalshi`), which could pick up a similarly named event.
23. **Live fills use the size displayed at the first crossing** (`LiveFeed.fillable`), with no
    volume cap; the order-book recordings are not used for fills yet.
24. **Settlement fixes (2026-11-28, fixed):** the winner shadow book now settles only once Kalshi
    has posted a winner (live results can lag ESPN's "final"), and round-leader payouts cover every
    market seen during the event, not just those quoted at the settlement moment
    (`Engine._round_payouts`, `Engine.step`).

## Tests

25. **Test coverage is thin** (open): `tests/` covers de-vig, the quote grid, phases and name
    matching. There are no tests for the simulators, ratings causality, the backtester ledger
    (it asserts reconciliation at run time) or the live feeds. Good candidates: a ratings
    causality test (a rating must not change when later events are appended), simulator invariants
    (probabilities sum to 1, tie counts), `Book` fee rounding and ledger reconciliation, and
    `HistoricalFeed.frame` never exposing holes after `t`.
26. **Regenerating `market_panel_1h` moves the market-comparison numbers slightly** (accepted).
    The panel is rebuilt by `scripts.audit_markets` from the current candles and snapshots; after
    the leftover winner candles were fetched and the snapshot fixes, the 2026 market moved from
    2.649 to 2.659 and the fitted blend weight from 0.698 to 0.705. Pre-registered tests keep the
    values they were registered and scored with.
27. **`scripts/` imports from each other** (`compare_round_leader` and `backtest_winner` import
    from `audit_markets`; `eval_round_leader` from `eval_sim`; `live` and `backtest_winner` from
    `build_playback` / `backtest_round_leader`). Shared helpers belong in `pgasim/` (open, refactor).

## Review fixes (2026-11-28)

28. **Desk UI (fixed):** live polling stopped for good after one failed read and the page kept
    saying "Live" (now it keeps polling, shows `STALE` with the state's age and failed polls, and
    `scripts.live` writes `ui/live_state.json` atomically); a leftover live state older than 6 h no
    longer hides playback, and the event selector loads in live mode too; signal tags in playback
    were coloured by their final status before the fill was known (look-ahead in the display); the
    open-position count and ● marker included the winner shadow book; "Blend" showed the simulator
    value without saying so when there is no Kalshi quote (now grey italic with *); playback files
    from `scripts.live replay` had no `tickers`/`names` and crashed the desk; "Market traded now"
    renamed "Target market" (the engine may still skip trading, #2); chart labels readable at 400 px.

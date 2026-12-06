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
   de-vigging over the others inflates them. Since the H2c correction (docs/PREREGISTRATION.md)
   the blend keeps the model probability U of alive players without a usable quote: the quoted
   blend sums to 1 - U instead of 1 (`signals` in `scripts/backtest_round_leader.py`,
   `Engine.blend`), and `kelly_targets` treats the rest as "none of these". The live engine also
   refuses to trade while U > 3 % (`MAX_UNMATCHED` in `pgasim/live/engine.py`); in the backtests
   that guard is a reported sensitivity (`--sensitivity guard3`), off by default. The de-vigged
   market itself is still spread over the quoted players only.
3. **Historical round-leader / top-N candles exist only for markets with > 100 contracts traded**
   over their lifetime (accepted; `MIN_VOLUME` in `scripts/fetch_kalshi.py`), a filter chosen with
   hindsight. Since the H2c correction it is applied causally as well: a market is traded and
   de-vigged at t only once more than 100 contracts traded in candles ending at or before t
   (`MIN_VOLUME` in `pgasim/markets/backtest.py`; `signals` in the backtests,
   `HistoricalFeed.frame` in replays), so the hindsight set no longer decides what is tradable.
   Markets that never reached 100 still have no candles, so their players count as unquoted
   (their model mass is kept, #2). Replays therefore lack quotes for thin markets, and the
   engine's 3 % guard often blocks R3 trading in replays. Live recordings capture every market
   and are not filtered by volume. A full-universe candle fetch is outstanding.
4. **`match_events` (date + name tokens) is only reliable for winner markets** (fixed for the
   round-leader work). Round-leader markets settle on Thursday-Saturday and were sometimes matched
   to the previous week's event. All round-market code now maps through the winner market's
   tournament code (`compare_round_leader.py`, `HistoricalFeed._markets`). Any new code mapping
   non-winner Kalshi events to ESPN must do the same.
   **Winner matching itself mis-mapped three events (fixed 2026-12-05, I9):** the 2026 PGA
   Championship took `USODALP26` (a U.S. Open qualifying playoff settled that week, listed first)
   as its code, so `HistoricalFeed` and the replay saw no round-leader markets for it; the 2026 and
   2025 Opens were unmatched ("The Open Championship" has no token outside the stop list, and the
   opposite-field event tied at 0). `match_events` now skips Kalshi events titled qualifier /
   playoff / skins / LIV / Asian, scores strong-token overlap plus weak-token Jaccard (filler words
   only removed) as the tie-break, rejects only when both are 0, and keeps the best Kalshi event
   per ESPN event. Over all seasons exactly those three ESPN events change (PGA Championship 2026
   -> `PGC26`, The Open 2026 -> `THOC26`, The Open 2025 -> `KXTHEOPEN-25`); the duplicate rows
   `ASIANM26` (Bank of Utah week) and `PGC26LIV` are no longer returned. `HistoricalFeed` takes
   winner markets by event ticker (codes such as `25` are shared by `KXMASTERS-25`, `KXPGA-25`, ...)
   and prefers a code with round-leader markets. Fixture test: `tests/test_audit.py`.
5. **ESPN has no per-hole timestamps** (partly fixed by registration T1; still the largest
   causality risk). Historical hole completion times are estimated (`pgasim/data/snapshots.py`,
   `hole_times`). The old estimate (tee time + 14-17.5 min per hole by group size, no posting
   delay) ran early: against Kalshi group-market close times, 35.6 % of 2026 test-half anchors
   finished more than 10 min after it (44.7 % on the fit half), threesomes worst, and the 2026
   replay fell from 15.3x to 4.7x with every time shifted +10 min (I1 of the replay audit). Now
   (T1): tee + order x PACE[g] + LAG[g], PACE = {2: 14.22, 3: 17.50} min per hole, LAG = {2: 10,
   3: 33} min, fitted on fit-half anchors by `scripts.fit_pace` so the estimate errs late (test
   half: 8.7 % of 1,810 staggered anchors more than 10 min after it; median residual -26 min).
   Where Kalshi closes show a round ran later (weather delays, rounds finished the next morning,
   suspensions), `pgasim/data/timing.py` delays the holes further, never earlier: of 163
   event-rounds in the 41 events with anchors (Feb-Nov 2026), 86 get some delay, 21 a
   whole-round delay of 2 h or more and 14 a whole-round delay of less (`scripts.fit_pace`). The
   round-leader close flags 28 of the 117 round-leader event-rounds as suspended (close >= 2 h
   after the estimated end; this and every figure below to "the exclusion list stays at 17":
   `scripts.check_timing`, which also lists the 28 rounds). The first
   version delayed every hole of a flagged round, so in rounds whose staggered anchors show play
   finished on time (2026 WWT R1: 29 of 29 on time, delay 13.3 h; BMW R1, Baycurrent R1-R2, CJ Cup
   R3) or where only the last wave finished the next morning, the morning wave's holes were
   hidden for up to the round's whole residual (2.6-15.1 h) while the market priced them (biasing the re-scores against the model). Now
   only holes estimated after the last on-time anchor's actual finish minus 30 min take the
   round-leader delay; 10 of the 12 anchored flagged rounds are no longer blinded (11 have an
   on-time anchor; in 2026 Genesis Scottish Open R3 the anchors' own running maximum still delays
   every hole by 2.2 h or more). Leave-one-tee-group-out (one tee group's anchors hidden, every
   other anchor kept): 3.0 % of the 2,847 staggered anchors finish more than 5 min after the
   estimate (fit half 2.5 %, test half 3.3 %). The same review found a tie bug: anchors with the
   same estimated finish (1st- and 10th-tee groups teeing off together) took the running maximum
   at whichever came first, so some anchored players' holes were visible before their own anchor;
   tied anchors now share their maximum. The 17
   rounds still delayed whole (no on-time anchor; 2 in the round-leader test half) are listed by
   `timing.suspect_table` and every T1 / H2c / H3c re-score is also reported without them.
   A later review found the same gap below the suspension threshold: with the round-leader close
   less than 2 h late, only the round's last estimated hour took the delay, so in a round without
   staggered anchors lateness built up earlier in the day was ignored. Such a round (no on-time
   anchor) now has every hole delayed by the residual: 11 event-rounds in 2026, 6-97 min, 4 in the
   round-leader test half, none with staggered anchors (15,646 hole times delayed beyond the
   last-hour rule). Leave-all-out check, every staggered anchor of the 24 anchored rounds with a
   residual of 0-2 h hidden: 3.2 % of their 934 anchors finish more than 5 min after the delayed
   estimate (last-hour rule 10.1 %; rounds with no positive residual 2.6 % of 1,007; with the
   other tee groups' anchors kept, 4.1 % in those 24 rounds); the remaining misses are lateness the
   round-leader close does not show (morning waves later than the afternoon, groups finishing a
   few minutes after the close). Rounds with an on-time anchor are unchanged. They are not suspect
   rounds (the exclusion list stays at 17). **Open:** (a) rounds without anchors (all of 2016-2025 and
   early 2026 rounds without round-leader markets) keep the pace estimate, so a suspension there
   is still treated as if played straight through; a market-based suspension flag for those rounds
   was out of scope; (b) in the 17 suspect rounds the model is still blind to the whole round
   until the round-leader close (reported with and without them); (c) `timing.observed` is a
   hook with no source yet (live recordings, a paid feed). `scripts/eval_round_leader.py` now uses
   `hole_times` for its conditions estimate (it used its own 16.7 min/hole). The running maximum
   is per (event, player); it was per player, which leaked across events if `hole_times` was
   given several events at once (no caller did). Live recordings have observed times and remain
   the real test (H2b). Sensitivity runs (`PGASIM_TIMING=median3`, `PGASIM_TIMING_ANCHORS=0`)
   write their tables under a filename suffix (`snapshots.timing_tag`); they used to overwrite the
   primary `snapshots_1h`, round-leader panels and so on. `tests/test_processed_fresh.py` fails
   when the committed `snapshots_1h` no longer matches the timing code (it once did: 10 of 41
   anchored events, built before the tie / tail fixes).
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

16. **Fills are modelled from hourly candles** (accepted; rule tightened by the H2c correction).
    Until H2c the rule compared the limit (the decision candle's ask close) with the next
    candle's ask low, which almost always equals it, so nearly every order filled at the decision
    quote, even stale asks nobody traded at; and the size cap used the volume of the hour *after*
    the order (largest when news moves the price: a look-ahead in the strategy's favour). Now
    (`fill_ok`, `fill_cap`, `fillable` in `pgasim/markets/backtest.py`, shared by both backtests
    and `HistoricalFeed.fillable`): in YES terms a YES buy / NO sell needs a traded price at or
    below the limit in the first candle starting at or after t (ending in [t + 1 h, t + 2 h)), a
    YES sell / NO buy a traded price
    at or above it, the candle must have volume, the fill is at the limit, and at most 25 % of
    min(volume of the candle ending in (t - 1 h, t], volume of the fill candle). Sensitivities:
    strictly through the limit, 1c slippage (`--sensitivity strict|slip1`). Still no queue
    position or depth; taker fee on every fill (resting fills on `quadratic` series would be
    fee-free). An hour with no candle means no change and no fill (conservative). For decisions
    not on the hour (about 7 % of round-leader snapshots) the fill candle is the one ending two
    full hours later (13:30 -> the 14:00-15:00 candle), never one that began before the order;
    the cap's previous hour is the last candle ending at or before t.
17. **The "market on itself" placebo is not zero for winner markets** (accepted, documented in
    PREREGISTRATION H3): the power de-vig moves probability to favourites, which harvests the
    favourite-longshot bias.
18. **The 2026 test half of the winner comparison was looked at for a few blend weights before the
    weight was fitted on 2025** (disclosed in MODEL.md 3).
19. **Replays include the fit half of 2026** and the test half has since been used (registration
    amendment of 2026-12-05, test-half usage log). The desk's season card now reads
    `data/playback/season.json` (`scripts.build_season`, #32), which reports the fit and test
    halves separately and is labelled exploratory; neither half is out of sample. Re-run 2026-12-05
(`python -m scripts.build_season 2026`): 0.59x (fit 0.95x, test 0.62x), G -0.54 % per round (CI
-2.47 .. +1.44).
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
    volume cap; the order-book recordings are not used for fills yet. It scans every recording in
    the 60 min after the order and fills at the first top of book at or through the limit, not
    only the first recording after the decision as the H5 text says ("first recorded book"); the
    code is unchanged (documented in the H2c entry, before H5 is scored). The H2c candle rule
    (#16) does not apply to live fills.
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
    **Extended 2026-11-29:** the effect on the H3 winner backtest is not slight. Re-running
    `scripts.backtest_winner 1000` on the current panel (one more 2025 event passes the quote
    filter, and several 2026 events change by tens of percent, mostly longshot YES fills) moves the
    test-half blend from +1.74 % to +2.93 % per event and H3b from +1.42 % to +1.51 %; neither
    verdict changes (PREREGISTRATION, H3 correction). The fitted constants (w = 0.698, k = 1.133)
    stay as registered. Any later panel rebuild should be followed by `scripts.backtest_winner`.
    **Extended 2026-12-05:** after the panel was rebuilt with T1, the H2c quote rule and the event
    mapping, the registered H3 rules give test-half blend -3.31 % per event (H3c, CI -5.14 ..
    -1.67 %; PREREGISTRATION results of 2026-12-05).
27. **`scripts/` imports from each other** (`compare_round_leader` and `backtest_winner` import
    from `audit_markets`; `eval_round_leader` from `eval_sim`; `live` and `backtest_winner` from
    `build_playback` / `backtest_round_leader`). Shared helpers belong in `pgasim/` (open, refactor).
28. **ESPN marks very high hole scores "OTHER" instead of a to-par value** (fixed, live and
    history). `pgasim/data/build.py` left `par` empty for those holes: 2,413 of 5.48M PGA Tour
    holes (strokes 8-16), so the tables slightly under-counted blow-up holes and 71-hole players
    looked better (and `HistoricalFeed` round-leader settlement waited for them). The live feed
    takes par from other players' marks on the same hole and applies ESPN's later score
    corrections; before that, one such hole (2026 Hero, R2) kept round 2 from settling.
    **History fixed 2026-12-05** (`recover_par` in `pgasim/data/build.py`): par = the modal par of
    the same (event, round, hole) if at least 90 % of marks agree, else the round's strokes minus
    its to-par minus the player's other holes' par if that is 3-5; kept only if strokes - par >= 3.
    PGA Tour: 2,383 of 2,413 recovered; the other 30 are 26 zero-stroke placeholder holes (rejected
    by the >= 3 rule) and 4 holes in 2 player-rounds with two "OTHER" holes each. Korn Ferry
    (`ntw`): 1,914 of 1,927. The tables are rebuilt and everything downstream (snapshots, hole
    tables, evaluations, backtests, playback) was re-run on 2026-12-05 (docs/PREREGISTRATION.md,
    results of 2026-12-05). The skill ratings were not rebuilt in that chain.
29. **Markets with no ask were dropped from the de-vig** (fixed by the H2c correction). A quote
    with ask $1 (nobody offering) was treated as unusable even when the bid was high, so a
    near-certain round leader (Travelers R1, 22:00) vanished and the renormalised blend gave the
    second favourite 99.9 %; only the 3 % guard stopped trading. Now `Engine.market_probs` and
    `quote_grid` (`pgasim/markets/audit.py`) price a no-ask market with bid >= 50c at
    (bid + 1) / 2 and drop it only when the bid is lower (its model mass is kept, #2). YES buys
    stay blocked while the ask is $1 (`kelly_targets`). Both panels were rebuilt with the new rule
    on 2026-12-05 (`scripts.audit_markets`, `scripts.compare_round_leader`); together with T1 and
    the event mapping the 2026 winner market's log loss moved from 2.659 to 2.592 (docs/MODEL.md 3b).
30. **The books could hold YES and NO on the same market** (fixed by the H2c correction):
    `kelly_targets` can buy the side opposite a holding, which locked $1 per pair and paid fees
    on it until settlement. `Book.trade` now nets after every buy, as Kalshi does: each YES/NO pair
    is redeemed for $1 at once (ledger row `pair` / `redeem`, cash +$1 per pair, cost reduced by
    the same amount). Settlement value is unchanged; the redeemed dollar frees room under
    `MAX_DEPLOYED` at once. `Book.cost` is the book's net cash outlay (so the pair's cost beyond
    the $1 stays counted: it is spent), and sales now subtract their proceeds net of the sell fee
    (they subtracted the gross proceeds). `scripts.explore_side_split` attributed P&L by `side` and so left
    redemptions out of both the YES and NO parts; it now uses `side_pnl` (pgasim/markets/backtest.py),
    like `Engine._settle`: each redeemed pair's $1 half to each side, YES + NO = total, column
    `pnl_pair` (fixed 2026-12-05; re-run the same day, correction under the 2026-11-29 exploratory
    entry in docs/PREREGISTRATION.md: test-half blend, round leaders YES +0.27 % / NO -2.02 %,
    winners YES -0.50 % / NO -2.60 % per unit).
31. **Overlapping round books** (fixed 2026-12-05, I8). The engine settled a round book only once
    every alive player showed 18 x r holes on ESPN, so a book waited for holes ESPN never posted
    ("OTHER" scores, #28) while the next round's book traded on the same bankroll: an audit of the
    previous `data/playback` files found 23 later-round books filling before the earlier round
    settled, with open round books costing up to 102 % of the bankroll against `MAX_DEPLOYED` 50 %
    (the later book was also sized on the pre-settlement bankroll). Now a round book settles when
    Kalshi settled the round, at Kalshi's settlement values (`HistoricalFeed.round_settlement`:
    last `settlement_ts`, `settlement_value` in `kalshi_markets`; `LiveFeed.round_settlement`: first
    recording with every result); ESPN scores only when Kalshi has none (`Engine._round_payouts`),
    and live only after 12 h without a Kalshi result once ESPN shows the round complete
    (`SETTLE_WAIT`, source `espn-timeout`). A review found live settlement would still almost
    always have come from ESPN: the recorder asked Kalshi only for *open* events, so a round's
    event dropped off the poll list within 30 min of closing, usually before its results were
    posted (and a finished tournament was not polled at all, so the winner result was missing
    too). The recorder now keeps every event of the tournament until the ESPN event is over and
    then keeps polling them for up to 72 h until all are settled. The same review found the cap
    of the per-event engine was per book, so R(r+1) could trade before R(r) settled and the two
    together exceed 50 % (11 of the 79 2026 R1 / R2 rounds settled after the next round-leader
    book's window opened; `scripts.check_timing`);
    `MAX_DEPLOYED` now applies across the event's unsettled round books plus pending round buys
    (`Engine._open_round_cost`), as in account mode.
    `HistoricalFeed.times()` adds a frame at the first hour mark after each settlement. The engine
    asserts the cap after every fill and at every settlement (`Engine._check_exposure`: cost of the
    open round books <= 50 % of the bankroll + 1c per buy fill for Kalshi's per-order fee rounding).
    `scripts.build_season` reports the remaining overlaps and the peak open cost / bankroll of the
    season account (`overlaps`, `peak_open_share` in season.json). Engine amendment registered
    before H2b / H4c / H5 are scored (PREREGISTRATION, amendments of 2026-12-05 (c)).
32. **The replay's season multiple was synthetic and concentrated** (fixed 2026-12-05, I5 / I6).
    `build_playback` starts every event at $1,000 and the desk multiplied the per-round returns of
    all events, chaining opposite-field events that were played on the same money in the same week
    and never testing capacity; and a few rounds carried most of the growth. Now
    `scripts.build_season` runs every 2026 event on one `Account` (`pgasim/live/engine.py`): frames
    of all events in one time order, books sized off the account bankroll as it stands,
    `MAX_DEPLOYED` across all open round books of all events plus pending buys, P&L credited when
    Kalshi settles. `pgasim/markets/report.season_summary` reports the multiple, fit / test
    multiples, the multiple without the best 1 / 3 / 10 rounds, the top-10 share of log growth, G
    with a bootstrap CI over events, the multiple's CI and the YES / NO P&L; a fixed-$1,000-per-round
    pass (the backtests' unit) is reported beside it. Output: `data/playback/season.json` (also git
    commit and numpy / scipy versions); the desk's season card plots the account against settlement
    time with the test half shaded, labelled "Exploratory replay, not a test", next to the
    registered H2 verdict. Re-run 2026-12-05 with the T1 timing and H2c execution: 38 events, 99 round
    books, **0.59x** (fit 0.95x, test 0.62x; without the best 1 / 3 / 10 rounds 0.44x / 0.28x /
    0.13x), G -0.54 % per round (CI -2.47 .. +1.44), peak open cost 49.9 % of the bankroll, 0
    overlaps, 0 unsettled; fixed $1,000 per round G -0.57 % (test -1.02 %). Exploratory. The
    card's verdict list (`verdict` in season.json) is read from the H2-family rows of the
    PREREGISTRATION summary table when `build_season` runs; season.json was rebuilt after the H2c
    row was added (same figures).
33. **Kelly sizes were not reproducible across machines** (fixed 2026-12-05, I12). `kelly_targets`
    solved with scipy's L-BFGS-B; the replay gave 15.30x on one machine and 15.18x committed (Genesis
    R1 +11.9 % vs +13.3 %), because the optimiser's stopping point, and with it `int(size)`, differed
    across builds. Now a pure-numpy log-barrier Newton method on the same objective (analytic
    gradient and Hessian, barrier 1e-3 .. 1e-14 with at most 60 steps each, backtracking; legs
    under 0.001 contract set to 0), and whole contracts `int(x + 1e-6)` (`contracts`) in the engine
    and `backtest_round_leader`. `tests/test_kelly.py`: KKT conditions, utility never below the old
    solver on fixed problems, golden sizes.

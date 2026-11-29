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
   every market. **The quoted set depends on the outcome** (review 2026-11-28): volume is counted
   after the event, and a player who goes on to lead always trades, so pre-round 100 % of leaders
   have candles against 39 % of non-leaders at sim probability <= 0.2 %. De-vigging over the quoted
   set inflates the market's p(leader); the blend gets the same boost (blend vs sharpened stays
   fair), but simulator-alone vs market comparisons are tilted towards the market. A reviewer's H2
   run with a causal universe (tradeable once cumulative volume by t exceeds 100), on the code
   before the review fixes, gave test +1.50 % against +1.39 % on the same code: not material for
   H2 (scratch analysis, not a committed script).
4. **`match_events` (date + name tokens) is only reliable for winner markets** (fixed for the
   round-leader work). Round-leader markets settle on Thursday-Saturday and were sometimes matched
   to the previous week's event. All round-market code now maps through the winner market's
   tournament code (`compare_round_leader.py`, `HistoricalFeed._markets`). Any new code mapping
   non-winner Kalshi events to ESPN must do the same.
5. **ESPN has no per-hole timestamps** (accepted, the largest causality risk). Historical hole
   completion times are estimated (`pgasim/data/snapshots.py`, `hole_times`: tee time + 14-17.5 min
   per hole by group size, monotone per player). Weather suspensions are invisible, so around
   delays the historical "state at t" can include holes not yet played. Checks so far: lead-lag of
   hourly market vs model changes (market leads slightly; docs/MODEL.md 3, 3c). **New evidence
   (review 2026-11-28):** estimates do run ahead of the real finish at the end of rounds (John
   Deere 2026 R3: last hole estimated 21:35 UTC, the market still open at 0.50 / 0.19 / 0.29 at
   22:00 with 30,500 contracts traded in the next hour; before the fixes, in 55 of 94 event-rounds
   the model had the leader above 0.999 at the last snapshot while the market's median was 0.92;
   in the rebuilt table 45 of 101, market median 0.94 (reviewers' counts)). The backtest and the
   engine no longer decide once the estimated state has the round finished (#33). And the
   round-leader edge needs the latest hour of hole data: with the simulator one hour stale the
   log-loss gain is -0.012 (CI -0.069 .. +0.051) and the trading edge negative (MODEL.md 3c,
   PREREGISTRATION H2 re-run). A speed edge and look-ahead look the same in hourly data. **Follow-up (2026-11-29,
   `scripts/check_hole_timing.py`):** with hole times delayed and the blend refitted the gain
   stays positive (+0.042 at 60 min), and big holes move the market within ~10-20 min of the
   estimates, so the estimates are not systematically early by much; but the H2 trading result
   turns negative at a 15-minute delay (MODEL.md 3c). `scripts/eval_round_leader.py` uses a cruder 16.7 min/hole for its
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
    adopting it changes in-play behaviour and needs a full re-evaluation. Review 2026-11-28: 2.804
    is the RMSE against the pre-event rating, so it already contains rating error, and the
    simulators add a separate skill-uncertainty draw on top (`skill_sd`); the within-event R1/R2
    residual covariance (0.44 of 7.82) puts pure round noise near SD 2.72. Open, winner model.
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
    `sim_v1_probs_2025_2026.parquet` (v1 ratings), `round_leader_2023_2023.parquet` (old hole
    model). Current code reproduces v2 (`eval_sim` defaults), not v1. `hole_tables.pkl` was refitted
    on 2026-11-28 with v2 ratings and the corrected fit (#31).

## Live system

21. **Untested on a live event** (open). The live path was tested on synthetic recordings built
    from a past event (correct parsing, simulation, trading and settlement), and the recorder was
    run once against the real APIs before the Hero World Challenge (no Kalshi markets listed yet).
22. **Recorder picks the first ESPN event "in" progress** (`Recorder.current_event`); in
    opposite-field weeks that is whichever ESPN lists first (usually the main event). Once it
    records an event it keeps it, also after ESPN's "post", until Kalshi has settled it. Kalshi events
    are found by name-token overlap (`find_kalshi`), which could pick up a similarly named event.
23. **Live fills use the size displayed at the first crossing** (`LiveFeed.fillable`), with no
    volume cap; the order-book recordings are not used for fills yet.
24. **Settlement fixes (2026-11-28, fixed):** the winner shadow book now settles only once Kalshi
    has posted a winner (live results can lag ESPN's "final"), and round-leader payouts cover every
    market seen during the event, not just those quoted at the settlement moment
    (`Engine._round_payouts`, `Engine.step`).

## Tests

25. **Test coverage is thin** (open): `tests/` covers de-vig, the quote grid, phases, name
    matching and (since 2026-11-28) hole-model skill transmission, round-leader ties, fee rounding
    and the independent ledger audit. There are no tests for the simulators, ratings causality, the backtester ledger
    (it asserts reconciliation at run time) or the live feeds. Good candidates: a ratings
    causality test (a rating must not change when later events are appended), simulator invariants
    (probabilities sum to 1, tie counts), `Book` fee rounding and ledger reconciliation, and
    `HistoricalFeed.frame` never exposing holes after `t`.
26. **Regenerating `market_panel_1h` moves the market-comparison numbers slightly** (accepted;
    after the 2026-11-28 review the panel has 37 + 43 events and the 2025-fitted blend weight is
    0.709).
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

## Code review 2026-11-28 (six reviewers, three rounds; fixed unless marked)

Results before these fixes are kept in docs/PREREGISTRATION.md as registered; re-runs are appended
there and in docs/MODEL.md 3b / 3c (exploratory: those test halves had been scored). Counts in
these items that no committed script prints (e.g. 83 of 908 alerts, 18 % of rows, 70
player-events, 1.008) come from the reviewers' scratch analyses of the pre-fix code and are
given for orientation only.

29. **Majors missing from the snapshots (fixed).** Since 2025 ESPN adds an empty R3 row for every
    missed-cut player at a major; `scripts/build_snapshots.py` required 90 % tee-time coverage over
    all rows and dropped the 2025-26 Masters, U.S. Open and The Open (and 2020 RSM, 2021 Safeway).
    Coverage is now over rounds actually played.
30. **Event and listing matching (fixed).** `match_events` stop-worded every token of "The Open
    Championship" and "PGA Championship" and allowed date-only matches (a U.S. Open qualifier and
    "any LIV golfer" were matched to the PGA Championship, the Asian Games to Bank of Utah); it now
    requires a shared token, breaks ties by the share of the ESPN name matched and keeps one winner
    book per ESPN event. Non-PGA "winner" series are reclassified (`PGA_SERIES`), Kalshi's duplicate
    zero-volume listings are collapsed (`pgasim.markets.build`; they removed the 2026 PGA
    Championship winner from the comparisons), the 2025 majors no longer share the code "25"
    (`book_code`), and a dotted ticker (`KXPGA-25-J.S`) is no longer truncated by `cache_path`.
    `names.match` no longer gives a namesake not in the field another player's id (initials must
    agree at the last-name level) and matches compound surnames (Ayora Fanegas, Nørgaard Møller,
    Cantero Gutierrez, S.H. Kim). Opposite-field weeks remain the ambiguous case (#22).
31. **Round-leader simulator (fixed).** The hole tables were fitted with the skill term's sign
    reversed and indexed by a noisy prediction (~71 % of a rating gap reached the simulated round);
    the simulator added slope x field skill to a skill-0 baseline (~+1 stroke per round for every
    player with holes left). Now E[score | m] = m and a 4-stroke gap gives 4.0 strokes
    (`tests/test_models_money.py`). This changes H2's inputs; the registered constants are kept
    (PREREGISTRATION H2b amendment).
32. **Triple bogey or worse dropped (fixed).** ESPN's scoreType "OTHER" has no to-par value and
    those holes were dropped (2,377 holes, 108 in 2026), understating scores and blocking
    round settlement in the engine (it then waited for the final leaderboard, so rounds did not
    compound). `fill_par` takes the most common par of the other players on the same (event,
    round, hole), then (event, hole), and accepts only fills at least 3 over par; `LiveFeed` takes
    the course's par (same guard). At rotation (multi-course) events one round mixes courses, so
    the fill can pick another course's par for that hole number; the >= 3 guard limits it.
33. **End-of-round look-ahead in the backtest and engine (fixed, see #5).** Decisions are skipped
    once the estimated state has every alive player through the round (`round_done`,
    `Engine._in_window`); the engine also keeps to H2's window (it traded overnight and up to
    12.5 h before a round: 83 of 908 round-leader alerts in the 2026 replays).
34. **Backtest mechanics (fixed):** a missing signal became p = 0 (buy NO on everyone); bid and
    ask came from different candles (`groupby.last`); the off-hour pre-round decision could never
    fill (it now fills on the first candle whose hour lies after it); one hour's volume could be
    used twice on a market (YES and NO legs, consecutive decisions); the stale-simulator placebo
    fell back to the fresh simulator on 18 % of rows (it now uses the latest snapshot at least 1 h
    old). The ledger assertion was an identity; `audit_book` now recomputes every cash movement
    and checks positions and cash independently.
35. **Live engine (fixed):** a top-N or make-cut result could settle the winner shadow book (the
    market map had no kind); a restart dropped open positions and could overwrite the record
    (full state now persisted atomically and required to resume); pending orders were ignored in
    sizing; missing model output traded on a flattened market; an empty quote set crashed the
    step; pars from a leaderboard without courses were never refreshed; the recorder stopped at
    ESPN's "post", before Kalshi settled.
36. **Evaluation details (fixed):** `compare_round_leader` scored snapshots with no market as a
    uniform floor (the fit-half "simulator best" result came from them); leader labels used a
    NaN-skipping cumsum (5 event-rounds since 2016, none in 2026); MDF players left the field 30
    min after their own last hole instead of when the round's field finished (a small look-ahead);
    the 2019 RBC Canadian Open (no R3 hole data) is excluded; two MARKET_AUDIT numbers now come from
    `scripts.audit_markets`.
37. **H1's registered loss is mostly placeholder listings** (accepted; registered rule kept). The
    registered "buy every ask below $1" book includes listings with no bid and quotes over 24 h
    old; with usable quotes only the test loss is -15 % / -12 % instead of -34 % / -25 %
    (exploratory row in `scripts.test_h1_topn`).
38. **H2's corroboration is not independent** (accepted, wording fixed in README / MODEL /
    PREREGISTRATION): H2 was registered after the round-leader log-loss test half was seen, on the
    same event-rounds; the replay re-runs the same test; the stale-signal check cannot separate a
    speed edge from look-ahead. H2b is the only independent test.
39. **Weather-shortened events are simulated with hindsight on the number of rounds** (open,
    small): `n_rounds` comes from the winner's rounds, so Zurich 2016, Pebble Beach 2024 and
    Bermuda 2026 (in the 2026 winner test panel) are simulated as 54-hole events from the start.
40. **Players whose last-round holes ESPN lacks are treated as withdrawn** (open, small): 70
    player-events since 2016, none a contender (`snapshots_1h[won].alive` all True).
41. **Remaining small items** (open): the edge test uses the unrounded fee (`fee_pc`) while
    fills pay the rounded fee (realised fees 1.008 x the unrounded total in the H2 test ledger);
    YES and NO in the same market are held as two positions where Kalshi nets them; `cached()`
    never refreshes an entry (fetch leaderboards only after `endDate` + 1 day; 69 past markets
    still have an empty result in the cache); event 2277 has `player_id="None"` for all rows;
    replay decision times differ slightly from the backtest's (docs/LIVE.md).
42. **Bid-only quotes were masked (fixed).** `quote_grid` treated an ask of $1 as unusable even
    with a bid of 95-99.9c, and the hourly grid then carried an older, much lower mid forward,
    exactly when the market had all but settled on a leader or winner (Mexico Open 2026 R1:
    Vilips scored at 1.3 % while bid at 95c). It flattered the model against the market in
    `compare_round_leader` (test-half gain +0.093 before this fix, +0.082 after) and slightly in
    `audit_markets` / `compare_market`. Bid-only quotes are now kept (test in `tests/test_audit.py`).
    The live engine still drops them (no trading on such quotes).
43. **Live fills can reuse displayed size across minutes** (open, small): `Engine._fill_orders`
    shares a market's available size only within one call, so orders filled on different minutes
    can each use the same displayed size (#23).

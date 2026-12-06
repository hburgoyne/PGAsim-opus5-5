# Architecture

How the code is organised, how data flows through it, and which script produces which file.
For *why* things are the way they are, see `docs/MODEL.md`, `docs/MARKET_AUDIT.md` and
`docs/PREREGISTRATION.md`; for known weaknesses, `docs/KNOWN_ISSUES.md`.

## Data flow

```
 public APIs                raw cache (committed)          processed tables (committed)
 ───────────                ─────────────────────          ────────────────────────────
 ESPN pga/eur/ntw/liv ──► data/raw/espn[_<league>]/ ──► pgasim.data.build ──► events, results,
   (scripts.fetch_espn)       calendar/ leaderboard/ holes/                      rounds, holes [_<league>]
 Kalshi ───────────────► data/raw/kalshi/ ─────────► pgasim.markets.build ──► kalshi_series/events/
   (scripts.fetch_kalshi)     series/ events/ markets/ candles_60m/          markets, kalshi_candles_60m
 OWGR ─────────────────► data/raw/owgr/ ───────────► scripts.fetch_owgr ───► owgr_players, owgr_weekly
 Open-Meteo ───────────► data/raw/openmeteo/ ──────► scripts.fetch_weather ► courses, weather_hourly
 DataGolf (public pages) ► data/raw/datagolf/  (GIT-IGNORED: personal-use terms; not used by models)

 kalshi_markets + ESPN ► scripts.fit_pace ─────► timing_anchors    (Kalshi group / round-leader closes)
 processed tables ──► scripts.build_snapshots ──► snapshots_1h      (causal hourly player states)
                  ──► pgasim.models.skill ──────► ratings_rounds    (written by the ratings rebuild below)
                  ──► scripts.eval_sim ─────────► sim_<tag>_probs_<first>_<last>   (B0, B1, simulator)
                  ──► scripts.audit_markets ────► market_panel_1h, audit_*        (+ prints the audit)
                  ──► scripts.eval_round_leader ► round_leader_<season>_<season>[_hourly]
                  ──► scripts.compare_* / backtest_* / test_h1_topn ──► h1_topn, h2_backtest_*, h3_backtest_*,
                                                                         round_leader_vs_market_2026
                  ──► scripts.build_playback ───► data/playback/*.json  (UI replays via the live engine)
                  ──► scripts.build_season ─────► data/playback/season.json (one account, all events)

 live (user's machine): pgasim.live.recorder ─► data/live/<espn id>/ (git-ignored)
                        pgasim.live.feed.LiveFeed ─► pgasim.live.engine.Engine ─► state.json ─► ui/desk.html
```

## Packages

| Module | Role |
|---|---|
| `pgasim/http.py` | Throttled GET client with retry/backoff (`Client`), gzip-JSON cache (`cache_path`, `read_cache`, `write_cache`, `cached`). Every fetch goes through it; writes are atomic (tmp + rename). |
| `pgasim/data/espn.py` | ESPN fetcher per league (`ESPN(league)`): calendar, leaderboard, hole-by-hole scoreboard. PGA cache in `data/raw/espn/`, others in `data/raw/espn_<league>/`. |
| `pgasim/data/build.py` | Raw ESPN -> `events`, `results`, `rounds`, `holes` (PGA unsuffixed, other tours `_<league>`). Picks the stroke-play competition (`_main_competition`), derives hole par from ESPN's per-hole score-to-par (`recover_par` fills holes ESPN marks "OTHER": modal par of the hole, else the round's to-par), drops placeholder rounds (period > 10). |
| `pgasim/data/snapshots.py` | Estimated hole completion times (`hole_times`: tee time + order x `PACE[g]` + `LAG[g]` by pace group `pace_group`, fitted by `scripts.fit_pace` (T1), then the `timing` delays, monotone per (event, player); `PGASIM_TIMING=median3` / `PGASIM_TIMING_ANCHORS=0` for the T1 sensitivities; `timing_tag` / `tagged` put `_median3` / `_noanchors` into the filename of every table derived from the hole times, written and read by `build_snapshots`, `eval_sim`, `audit_markets` (market panel, `audit_market_vs_b0`), `compare_market`, `eval_round_leader`, `compare_round_leader`, both backtests, `explore_side_split`, `season_montecarlo`, `build_playback` / `build_season` (`data/playback<tag>`), so a sensitivity run never overwrites the primary files; the large `_median3` intermediates `sim_v2_probs_2016_2026`, `snapshots_1h`, `market_panel_1h` and `audit_market_vs_b0` are not committed and are rebuilt with the variable set, the small `_median3` backtest and `round_leader_vs_market_2026` outputs are committed: docs/DATA.md), causal alive status (`alive_at`: cut only once the whole field finished the cut round; WD 30 min after the last hole), hourly snapshot table (`snapshot_table`). |
| `pgasim/data/timing.py` | Delay-only corrections of the estimated hole times (T1): `load_anchors` (staggered Kalshi group finishes and round-leader closes from `timing_anchors`), `retime` (running-max delay from the anchors, tied estimated finishes sharing their maximum; when the round-leader close is >= `SUSPEND_H` after the estimated end, that delay for the holes estimated after the last on-time anchor's finish minus `TAIL_MARGIN_MIN`, or the whole round without an on-time anchor; with a smaller positive delay, the whole round when it has no on-time anchor, else the round's last estimated hour), `suspect_rounds` / `suspect_table` / `suspect_mask` (the whole-round cases, for the T1 exclusion sensitivity), `observed` (hook for observed hole times; none yet). |
| `pgasim/data/weather.py` | Geocoding of ESPN course towns (with manual overrides) and Open-Meteo hourly archive. Weather is fetched but **not yet used by any model**. |
| `pgasim/markets/kalshi.py` | Kalshi public API client and `PGA_SERIES` (series ticker -> market kind). Merges live and `/historical` endpoints. |
| `pgasim/markets/build.py` | Raw Kalshi -> `kalshi_series`, `kalshi_events`, `kalshi_markets` (incl. `settlement_ts`, `settlement_value`), `kalshi_candles_60m` (accepts both candle field spellings). |
| `pgasim/markets/audit.py` | Event matching Kalshi <-> ESPN by settlement date + names (`match_events`: qualifier / playoff / skins / LIV / Asian titles skipped, strong-token overlap + weak-token Jaccard, best Kalshi event per ESPN event; use it on winner markets only, see KNOWN_ISSUES #4), round start times, phase labels, `power_devig`, `linear_devig`, `quote_grid` (hourly bid/ask carried forward, placeholder quotes masked). |
| `pgasim/markets/report.py` | `season_summary`: multiple from summed ln(1 + R), fit / test multiples, drop best 1 / 3 / 10, top-10 share, G with a bootstrap CI over events, YES / NO P&L (season replay). |
| `pgasim/markets/backtest.py` | Trading primitives shared by every backtest and the live engine: H2 constants (`EDGE`, `KELLY`, `MAX_DEPLOYED`, `FILL_SHARE`, `MIN_VOLUME`), the H2c candle fill rule (`fill_ok`, `fill_cap`, `fillable`; sensitivity switches `FILL_RULE`, `SLIPPAGE`), Kalshi fee (`fee`, rounded up per order), `Book` with a ledger and YES/NO netting, `kelly_targets` (fractional multi-outcome Kelly, deterministic log-barrier Newton solve `_kelly_newton`), `contracts` (whole contracts, `int(x + 1e-6)`), `side_pnl` (YES / NO attribution of a ledger, redeemed pairs half to each side; used by `Engine._settle` and `explore_side_split`). |
| `pgasim/models/baselines.py` | B0 leaderboard baseline, `winner_log_loss` (the project metric: time-averaged per event, p floored at 1e-4 and renormalised over alive players). |
| `pgasim/models/skill.py` | Causal skill ratings (`run_ratings`), all-tour round loader (`all_tour_rounds`), `SkillParams` (the tuned defaults), `current_ratings` for a live field. |
| `pgasim/models/owgr.py` | OWGR log points as of the week before each event (`owgr_asof`), used as the ratings' prior. |
| `pgasim/models/sim.py` | Winner simulator (round-level Gaussian, cut, ties, conditional-MC smoothing of win probabilities), `cut_rule`, `mu_field`. |
| `pgasim/models/holes.py` | Hole score tables by par and expected score (`fit_tables`, `HoleTables.dist`, `sample`); fitted tables in `data/processed/hole_tables.pkl`. |
| `pgasim/models/roundsim.py` | Hole-by-hole simulation to the end of a target round; round-leader probabilities with dead-heat shares. |
| `pgasim/names.py` | ESPN <-> Kalshi player-name matching (nicknames, Nordic letters, suffixes, initials). Used by the live feeds; older analysis scripts still use exact keys (KNOWN_ISSUES #1). |
| `pgasim/live/feed.py` | `Frame` (everything knowable at one moment) and two feeds with the same interface: `HistoricalFeed` (cached ESPN + hourly candles, backtest fill rule, Kalshi round settlements from `kalshi_markets`) and `LiveFeed` (recordings, observed hole times, recorded quotes for fills, round settlements from recorded results); both have `round_settlement(r, t)` (`LiveFeed` reads only recordings stamped at or before t; `HistoricalFeed` ignores t). `LiveFeed.times` gives 5-min frames along the scoreboard recordings plus hourly frames for Kalshi recordings made after the last one (the 72 h carry). |
| `pgasim/live/engine.py` | `Engine.step(frame)`: player state, winner and round-leader simulations, de-vigged market, blends, H2 paper trading with compounding per settled round (round books settle at Kalshi's settlement time and values; ESPN scores only as fallback), exposure assertion (`_check_exposure`), winner shadow book, UI state. `Account`: one bankroll and one `MAX_DEPLOYED` cap shared by several engines (season replay; opt-in). |
| `pgasim/live/recorder.py` | Live ESPN + Kalshi recorder (60 s), raw files under `data/live/<espn id>/`; keeps a Kalshi event until its results are recorded and a finished tournament's events up to 72 h until all are settled. |

## Scripts (entry points; run as `python -m scripts.<name>`)

| Script | Does | Writes |
|---|---|---|
| `fetch_espn <first> <last> [league]` | ESPN calendars, leaderboards, holes | `data/raw/espn[_league]/` |
| `fetch_kalshi meta` / `candles 60 <kinds>` | Kalshi metadata / hourly candles (one process: shared throttle) | `data/raw/kalshi/` |
| `fetch_owgr` | OWGR ids by name + weekly history | `owgr_players`, `owgr_weekly`, `data/raw/owgr/` |
| `fetch_weather` | geocoding + hourly weather 2016+ | `courses`, `weather_hourly` |
| `snapshot_datagolf` | this week's public DataGolf pages | `data/raw/datagolf/` (git-ignored) |
| `fit_pace` | timing anchors from Kalshi close times; prints PACE / LAG (fit half, T1) and the test-half check | `timing_anchors` (constants copied into `snapshots.py` by hand) |
| `check_timing` | T1 validation figures: round classes, suspended-round listing, leave-all-out and leave-one-tee-group-out checks, Kalshi settlement vs estimated round end (PREREGISTRATION T1, KNOWN_ISSUES #5) | nothing (read-only, ~20 s) |
| `build_snapshots` | hourly causal states, 2016+ stroke play with tee times | `snapshots_1h` |
| `fit_hole_tables` | hole score tables, 2016-2023 | `hole_tables.pkl` |
| `tune_skill` | rating parameters by squared error, dev 2012-2020 | prints best (copy into `SkillParams`) |
| `tune_win` | recency / round SD by pre-tournament winner log loss | prints best (not adopted) |
| `eval_sim [first] [last]` | B0, B1, winner simulator on snapshots | `sim_<SIM_TAG>_probs_<first>_<last>` |
| `audit_markets` | phase-0 market audit tables | `market_panel_1h`, `audit_*`, stdout |
| `compare_market <tag>` | simulator vs Kalshi winner, blend fit 2025 / test 2026 (2026 also without T1 suspect-round hours) | stdout |
| `eval_round_leader <first> <last> [hourly]` | hole simulator for R1-R3 leaders | `round_leader_*` |
| `compare_round_leader` | round-leader model vs Kalshi, blend fit Jan-Jun / test Jul-Nov 2026 (also without T1 suspect rounds) | `round_leader_vs_market_2026` |
| `test_h1_topn` | pre-registered H1 | `h1_topn` |
| `backtest_round_leader [bankroll] [--sensitivity s] [--exclude-suspect]` | pre-registered H2 (H2c execution) + placebos | `h2_backtest_<bankroll>[_s][_xs]` |
| `backtest_winner [bankroll] [--sensitivity s] [--exclude-suspect]` | pre-registered H3 / H3b (H3c execution) + placebos | `h3_backtest_<bankroll>[_s][_xs]` |
| `season_montecarlo` | season bankroll simulation from H2 returns | stdout |
| `build_playback [season]` | replays events through the live engine, each event from $1,000 | `data/playback/` |
| `build_season [season] [--events ids] [--no-fixed] [--out path]` | every event of a season on one paper account (concurrent events share money), plus a fixed-$1,000-per-round pass; exploratory | `data/playback/season.json` |
| `live prep / record / run / replay` | live operations (see `docs/LIVE.md`) | `data/live/`, `ui/index.html` |
| `checkpointed.sh <min> <cmd…>` | runs a long command, commits + pushes `data/` every N minutes | git commits |

## Full rebuild from the committed raw cache (no network)

```bash
python -m pgasim.data.build && for lg in eur ntw liv; do python -m pgasim.data.build $lg; done
python -m pgasim.markets.build
python -m scripts.fit_pace                        # timing_anchors (PACE / LAG are fixed by T1)
python -m scripts.check_timing                    # T1 check figures (read-only)
python -m scripts.build_snapshots
python - <<'EOF'                      # ratings_rounds (v2: all tours + OWGR prior)
from pgasim.models.skill import all_tour_rounds, run_ratings
from pgasim.models.owgr import owgr_asof
r = all_tour_rounds(); x = run_ratings(r, None, owgr_asof(r))
x[x.tour == "pga"].to_parquet("data/processed/ratings_rounds.parquet", index=False)
EOF
python -m scripts.fit_hole_tables
python -m scripts.eval_sim 2016 2026              # ~30 min; v2 settings are the defaults
python -m scripts.audit_markets > /dev/null       # market_panel_1h + audit outputs, ~10 min
python -m scripts.compare_market v2
python -m scripts.eval_round_leader 2026 2026 hourly && python -m scripts.compare_round_leader
python -m scripts.backtest_round_leader 1000 && python -m scripts.backtest_winner 1000
python -m scripts.backtest_round_leader 1000 --exclude-suspect && python -m scripts.backtest_winner 1000 --exclude-suspect
python -m scripts.build_playback 2026 --rebuild
python -m scripts.build_season 2026               # ~2x build_playback (account + fixed passes)
python -m pytest -q tests
```

The hole tables (`hole_tables.pkl`) are refitted with `python -m scripts.fit_hole_tables` (after the
ratings rebuild, before `eval_round_leader`). The committed pickle was fitted with v1 ratings;
refitting with v2 ratings changes it slightly.

## Conventions

* **Causality first.** Anything used at time t must have been knowable at t: pre-event ratings
  only use earlier events; R3/R4 tee times count as known 14 h before the round; the cut counts
  once the whole field finished the cut round; quotes are candle closes at or before t, for
  markets with > 100 contracts traded by t; fills need a trade at or through the limit in a
  later candle, capped by the last known hour's volume (backtests) or a later recording (live).
* **Pre-registration.** A strategy or test is written into `docs/PREREGISTRATION.md` and committed
  before its test data is scored. Rules are never tuned on P&L. Results are appended, never edited.
* **Fit / test splits:** model-only work: dev ≤ 2020 or ≤ 2023, test later; winner market: fit 2025,
  test 2026; round-leader market: fit events starting before 2026-07-01, test after.
* **One metric:** time-averaged winner log loss (round leaders: dead-heat cross-entropy), each
  event (event-round) equal, p floored at 1e-4. Trading: G = mean ln(1 + R) per event (round),
  bootstrap CIs over events.
* **Numbers in docs come from scripts in this repo**; when code changes a number, re-run and
  update the doc (and say what changed).

## Duplicated logic to keep in sync

These are near-copies; a fix in one usually needs the same fix in the other:

* Wave assignment and per-(round, wave, par) conditions: `scripts/eval_round_leader.py` and
  `Engine.round_leader_probs` / `Engine._waves` (`pgasim/live/engine.py`); `wave_table` in
  `scripts/eval_sim.py`.
* In-event skill update (`pre * w + g) / (w + holes / 18)`): `scripts/eval_sim.py`,
  `scripts/eval_round_leader.py`, `Engine.player_state`, `scripts/tune_win.py`.
* Blend weights and sharpening exponents: `W_BLEND`/`K_SHARP` in `scripts/backtest_round_leader.py`
  and `scripts/backtest_winner.py`, `W_ROUND`/`W_WIN` in `pgasim/live/engine.py`
  (values fixed by the pre-registrations; do not change them without a new registration).
* Name matching: `pgasim/names.py` (new) vs `_key` in `scripts/audit_markets.py` and
  `name_key` in `pgasim/live/feed.py` (old, exact).
* Hole completion times: one estimate, `hole_times` (`pgasim/data/snapshots.py`), used by
  `scripts.build_snapshots`, `scripts.eval_round_leader` (its conditions; it had its own
  16.7 min/hole) and `HistoricalFeed`. Do not re-inline a pace. `scripts.fit_pace` re-implements
  the anchor residual (close - tee - 18 PACE) for the fit; `pace_group` is shared.
  `scripts.check_timing.lasthour_retime` copies `timing.retime` with the pre-amendment
  last-hour rule (comparison only): change both together.
* Par of "OTHER" holes: `recover_par` in `pgasim/data/build.py` (history: modal par per (event,
  round, hole) at >= 90 % agreement, else the round's to-par) and `LiveFeed._update_holes`
  (`pgasim/live/feed.py`, live: par per hole number from any mark seen so far). Same idea,
  different rules on purpose (a live feed has no final round to-par).
* Fill rule (H2c): one implementation, `fill_ok` / `fill_cap` / `fillable` in
  `pgasim/markets/backtest.py`, called by `run_round` (`scripts/backtest_round_leader.py`, also
  used by `backtest_winner`) and `HistoricalFeed.fillable`. Keep both callers on it; do not
  re-inline the rule. `LiveFeed.fillable` (recorded top of book) is a different rule on purpose.
* Tradable universe and unquoted mass (H2c): `MIN_VOLUME` applied causally in `signals`
  (`scripts/backtest_round_leader.py`, merge-as-of cumulative candle volume) and in
  `HistoricalFeed.frame`; the quoted blend scaled to 1 - U in `signals` (`norm`) and
  `Engine.blend`.
* Kelly sizing and whole contracts: `kelly_targets` + `contracts` in `pgasim/markets/backtest.py`,
  called by `run_round` (`scripts/backtest_round_leader.py`) and `Engine._decide`. Do not
  re-inline `int(...)` sizing.
* Round-leader settlement: Kalshi values (`HistoricalFeed.round_settlement` from
  `kalshi_markets`, `LiveFeed.round_settlement` from recordings) with the ESPN dead-heat rule as
  fallback (`Engine._round_payouts`); the backtests settle from ESPN scores
  (`scripts/backtest_round_leader.py`); an audit of the 2026 replay found no round where the two differ.
* No-ask quote rule (ask $1 with bid >= 50c -> mid (bid + 1) / 2, lower bid dropped):
  `quote_grid` in `pgasim/markets/audit.py` (feeds the market panels) and `Engine.market_probs`.

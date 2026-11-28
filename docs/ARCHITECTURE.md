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

 processed tables ──► scripts.build_snapshots ──► snapshots_1h      (causal hourly player states)
                  ──► pgasim.models.skill ──────► ratings_rounds    (written by the ratings rebuild below)
                  ──► scripts.eval_sim ─────────► sim_<tag>_probs_<first>_<last>   (B0, B1, simulator)
                  ──► scripts.audit_markets ────► market_panel_1h, audit_*        (+ prints the audit)
                  ──► scripts.eval_round_leader ► round_leader_<season>_<season>[_hourly]
                  ──► scripts.compare_* / backtest_* / test_h1_topn ──► h1_topn, h2_backtest_*, h3_backtest_*,
                                                                         round_leader_vs_market_2026
                  ──► scripts.build_playback ───► data/playback/*.json  (UI replays via the live engine)

 live (user's machine): pgasim.live.recorder ─► data/live/<espn id>/ (git-ignored)
                        pgasim.live.feed.LiveFeed ─► pgasim.live.engine.Engine ─► state.json ─► ui/desk.html
```

## Packages

| Module | Role |
|---|---|
| `pgasim/http.py` | Throttled GET client with retry/backoff (`Client`), gzip-JSON cache (`cache_path`, `read_cache`, `write_cache`, `cached`). Every fetch goes through it; writes are atomic (tmp + rename). |
| `pgasim/data/espn.py` | ESPN fetcher per league (`ESPN(league)`): calendar, leaderboard, hole-by-hole scoreboard. PGA cache in `data/raw/espn/`, others in `data/raw/espn_<league>/`. |
| `pgasim/data/build.py` | Raw ESPN -> `events`, `results`, `rounds`, `holes` (PGA unsuffixed, other tours `_<league>`). Picks the stroke-play competition (`_main_competition`), derives hole par from ESPN's per-hole score-to-par, drops placeholder rounds (period > 10). |
| `pgasim/data/snapshots.py` | Estimated hole completion times (`hole_times`: tee time + pace by group size, monotone per player), causal alive status (`alive_at`: cut only once the whole field finished the cut round; WD 30 min after the last hole), hourly snapshot table (`snapshot_table`). |
| `pgasim/data/weather.py` | Geocoding of ESPN course towns (with manual overrides) and Open-Meteo hourly archive. Weather is fetched but **not yet used by any model**. |
| `pgasim/markets/kalshi.py` | Kalshi public API client and `PGA_SERIES` (series ticker -> market kind). Merges live and `/historical` endpoints. |
| `pgasim/markets/build.py` | Raw Kalshi -> `kalshi_series`, `kalshi_events`, `kalshi_markets`, `kalshi_candles_60m` (accepts both candle field spellings). |
| `pgasim/markets/audit.py` | Event matching Kalshi <-> ESPN by settlement date + name tokens (`match_events`; reliable for winner markets only, see KNOWN_ISSUES), round start times, phase labels, `power_devig`, `linear_devig`, `quote_grid` (hourly bid/ask carried forward, placeholder quotes masked). |
| `pgasim/markets/backtest.py` | Trading primitives shared by every backtest and the live engine: H2 constants (`EDGE`, `KELLY`, `MAX_DEPLOYED`, `FILL_SHARE`), Kalshi fee (`fee`, rounded up per order), `Book` with a ledger, `kelly_targets` (fractional multi-outcome Kelly). |
| `pgasim/models/baselines.py` | B0 leaderboard baseline, `winner_log_loss` (the project metric: time-averaged per event, p floored at 1e-4 and renormalised over alive players). |
| `pgasim/models/skill.py` | Causal skill ratings (`run_ratings`), all-tour round loader (`all_tour_rounds`), `SkillParams` (the tuned defaults), `current_ratings` for a live field. |
| `pgasim/models/owgr.py` | OWGR log points as of the week before each event (`owgr_asof`), used as the ratings' prior. |
| `pgasim/models/sim.py` | Winner simulator (round-level Gaussian, cut, ties, conditional-MC smoothing of win probabilities), `cut_rule`, `mu_field`. |
| `pgasim/models/holes.py` | Hole score tables by par and expected score (`fit_tables`, `HoleTables.dist`, `sample`); fitted tables in `data/processed/hole_tables.pkl`. |
| `pgasim/models/roundsim.py` | Hole-by-hole simulation to the end of a target round; round-leader probabilities with dead-heat shares. |
| `pgasim/names.py` | ESPN <-> Kalshi player-name matching (nicknames, Nordic letters, suffixes, initials). Used by the live feeds; older analysis scripts still use exact keys (KNOWN_ISSUES #1). |
| `pgasim/live/feed.py` | `Frame` (everything knowable at one moment) and two feeds with the same interface: `HistoricalFeed` (cached ESPN + hourly candles, backtest fill rule) and `LiveFeed` (recordings, observed hole times, recorded quotes for fills). |
| `pgasim/live/engine.py` | `Engine.step(frame)`: player state, winner and round-leader simulations, de-vigged market, blends, H2 paper trading with compounding per settled round, winner shadow book, UI state. |
| `pgasim/live/recorder.py` | Live ESPN + Kalshi recorder (60 s), raw files under `data/live/<espn id>/`. |

## Scripts (entry points; run as `python -m scripts.<name>`)

| Script | Does | Writes |
|---|---|---|
| `fetch_espn <first> <last> [league]` | ESPN calendars, leaderboards, holes | `data/raw/espn[_league]/` |
| `fetch_kalshi meta` / `candles 60 <kinds>` | Kalshi metadata / hourly candles (one process: shared throttle) | `data/raw/kalshi/` |
| `fetch_owgr` | OWGR ids by name + weekly history | `owgr_players`, `owgr_weekly`, `data/raw/owgr/` |
| `fetch_weather` | geocoding + hourly weather 2016+ | `courses`, `weather_hourly` |
| `snapshot_datagolf` | this week's public DataGolf pages | `data/raw/datagolf/` (git-ignored) |
| `build_snapshots` | hourly causal states, 2016+ stroke play with tee times | `snapshots_1h` |
| `fit_hole_tables` | hole score tables, 2016-2023 | `hole_tables.pkl` |
| `tune_skill` | rating parameters by squared error, dev 2012-2020 | prints best (copy into `SkillParams`) |
| `tune_win` | recency / round SD by pre-tournament winner log loss | prints best (not adopted) |
| `eval_sim [first] [last]` | B0, B1, winner simulator on snapshots | `sim_<SIM_TAG>_probs_<first>_<last>` |
| `audit_markets` | phase-0 market audit tables | `market_panel_1h`, `audit_*`, stdout |
| `compare_market <tag>` | simulator vs Kalshi winner, blend fit 2025 / test 2026 | stdout |
| `eval_round_leader <first> <last> [hourly]` | hole simulator for R1-R3 leaders | `round_leader_*` |
| `compare_round_leader` | round-leader model vs Kalshi, blend fit Jan-Jun / test Jul-Nov 2026 | `round_leader_vs_market_2026` |
| `test_h1_topn` | pre-registered H1 | `h1_topn` |
| `backtest_round_leader [bankroll]` | pre-registered H2 + placebos | `h2_backtest_<bankroll>` |
| `backtest_winner [bankroll]` | pre-registered H3 / H3b + placebos | `h3_backtest_<bankroll>` |
| `season_montecarlo` | season bankroll simulation from H2 returns | stdout |
| `build_playback [season]` | replays events through the live engine | `data/playback/` |
| `live prep / record / run / replay` | live operations (see `docs/LIVE.md`) | `data/live/`, `ui/index.html` |
| `checkpointed.sh <min> <cmd…>` | runs a long command, commits + pushes `data/` every N minutes | git commits |

## Full rebuild from the committed raw cache (no network)

```bash
python -m pgasim.data.build && for lg in eur ntw liv; do python -m pgasim.data.build $lg; done
python -m pgasim.markets.build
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
python -m scripts.build_playback 2026
python -m pytest -q tests
```

The hole tables (`hole_tables.pkl`) are refitted with `python -m scripts.fit_hole_tables` (after the
ratings rebuild, before `eval_round_leader`). The committed pickle was refitted on 2026-11-28
with v2 ratings and the corrected fit; the script also prints `PRIOR_PAR` for
`pgasim/models/roundsim.py` and checks that E[score | m] = m. `scripts.build_playback` skips
events already in `data/playback/index.json`: delete the playback files first for a full rebuild.

## Conventions

* **Causality first.** Anything used at time t must have been knowable at t: pre-event ratings
  only use earlier events; R3/R4 tee times count as known 14 h before the round; the cut counts
  once the whole field finished the cut round; quotes are candle closes at or before t; fills
  need a later candle (backtests) or a later recording (live).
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
* Hole-model convention: `cond` per (round, wave, par) is a **skill-0** player's expected score
  (field holes adjusted by + slope x skill) in `scripts/eval_round_leader.py` and
  `Engine.round_leader_probs`; `roundsim.simulate_leader` uses cond - slope x skill and
  `PRIOR_PAR` must be the skill-0 prior (from `scripts.fit_hole_tables`).
* Decision window and end-of-round guard: `times` / `round_done` in `scripts/eval_round_leader.py`
  (used by `scripts/backtest_round_leader.py`) and `Engine._in_window`.
* Fill volume budget (25 % of the next hour per market, shared across orders):
  `run_round` in `scripts/backtest_round_leader.py` and `Engine._fill_orders`.
* One-hour-stale simulator (latest snapshot at or before t - 1 h; fresh = stale before the round):
  `signals` in `scripts/backtest_round_leader.py` and the exploratory line in
  `scripts/compare_round_leader.py`.
* Tournament code of a Kalshi book: `book_code` (`pgasim/markets/audit.py`); never split tickers
  by hand (the 2025 majors' winner books carry only the year).
* Par of "OTHER" holes: `fill_par` (`pgasim/data/build.py`) and `LiveFeed.frame`.

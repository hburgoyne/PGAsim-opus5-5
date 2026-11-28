# Guide for agents working in this repository

PGA Tour win-probability models and a test of whether they beat Kalshi's golf prediction markets
by enough to trade. Research code plus a paper-trading live system; **nothing here places real
orders**. Status and results: `README.md`.

## Read first (in this order)

1. `README.md`: status of each phase, one table.
2. `docs/ARCHITECTURE.md`: modules, data flow, which script writes which table, full rebuild
   order, duplicated logic that must stay in sync.
3. `docs/KNOWN_ISSUES.md`: known weaknesses, numbered. **Check it before reporting a finding**;
   cite the number if you confirm, extend or fix one.
4. As needed: `docs/MODEL.md` (models and results), `docs/PREREGISTRATION.md` (every test, its
   fixed rules and outcome), `docs/MARKET_AUDIT.md`, `docs/DATA.md`, `docs/LIVE.md`,
   `docs/PROJECT_BRIEF.md` (original plan and the F1 lessons behind the protocol).

## Environment

* Python 3.11+, `python -m pip install -e .` (numpy, pandas, pyarrow, requests, scipy).
  Tests: `python -m pytest -q tests` (fast, no network).
* All raw API responses are committed (`data/raw/`), and processed tables
  (`data/processed/*.parquet`) are committed too, so analysis needs **no network**. Re-running
  fetch scripts only requests what is not cached.
* Network fetches are slow: Kalshi rate-limits this cloud environment to ~2 requests/s (one fetch
  process at a time, shared throttle). In a cloud session, background jobs die when the session
  idles: wrap long jobs in `scripts/checkpointed.sh <minutes> <command>`, which commits and pushes
  `data/` periodically; every fetch is restartable.
* Rough run times: `scripts.build_snapshots` 5 min; ratings rebuild 15 s; `scripts.eval_sim 2016 2026`
  25-30 min (one season ~2 min); `scripts.audit_markets` ~10 min; `scripts.eval_round_leader 2026 2026 hourly`
  ~35 min; each backtest 10-20 min; `scripts.build_playback 2026` ~10 min.

## Ground rules (do not break these)

1. **Causality.** Anything used to predict or trade at time t must have been knowable at t. The
   main places this is enforced (and where leaks would hide): `pgasim/models/skill.py` (events in
   date order, pre-event ratings only), `pgasim/data/snapshots.py` (`hole_times`, `alive_at`: the
   cut only counts once the whole field finished the cut round), `pgasim/live/feed.py`
   (`HistoricalFeed.frame`: holes with `done_time <= t`, R3/R4 tee times only 14 h before the
   round, candles at or before t; `fillable`: only candles after the order), the evaluation
   scripts' snapshot construction, and `pgasim/live/engine.py`.
2. **Pre-registration.** Trading rules and hypothesis tests are written into
   `docs/PREREGISTRATION.md` and committed before their test data is scored. Never tune a rule on
   P&L. Results are appended under the entry; entries are never edited. The constants fixed by
   registrations (blend weights, sharpening exponents, `EDGE`, `KELLY`, `MAX_DEPLOYED`,
   `FILL_SHARE`) must not change without a new registration.
3. **Fit / test splits** (docs/ARCHITECTURE.md, Conventions): model-only work dev ≤ 2020 / ≤ 2023;
   winner market fit 2025, test 2026; round-leader market fit before 2026-07-01, test after. Do
   not score a new variant on a test half and present it as out of sample; label it exploratory.
4. **Numbers in docs must come from a script in this repo.** If a change moves a documented
   number, re-run the script and update the doc in the same change, saying what changed.
5. **Public repository.** No credentials, no personal data. DataGolf content is personal-use only:
   `data/raw/datagolf/` is git-ignored and must stay out of git. Live recordings (`data/live/`) are
   git-ignored by size.
6. **Paper trading only.** Do not add code that places orders on Kalshi.

## What to re-run after changing a module

| Changed | Re-run (in order) | Check |
|---|---|---|
| `pgasim/data/build.py`, `espn.py` | `pgasim.data.build` (+ leagues), then everything below | row counts in docs/DATA.md |
| `pgasim/data/snapshots.py` | `scripts.build_snapshots`, `scripts.eval_sim`, `scripts.audit_markets` | winner always alive (`snapshots_1h[won].alive` all True) |
| `pgasim/models/skill.py`, `owgr.py` | ratings rebuild (ARCHITECTURE), `scripts.fit_hole_tables`, `scripts.eval_sim`, `scripts.compare_market v2` | PGA RMSE 2021-24 (2.804) |
| `pgasim/models/sim.py` | `scripts.eval_sim`, `scripts.compare_market v2` | MODEL.md 3b |
| `pgasim/models/holes.py`, `roundsim.py` | `scripts.eval_round_leader 2026 2026 hourly`, `scripts.compare_round_leader` | MODEL.md 3c |
| `pgasim/markets/audit.py`, `build.py` | `pgasim.markets.build`, `scripts.audit_markets` | MARKET_AUDIT.md |
| `pgasim/markets/backtest.py` | `scripts.backtest_round_leader 1000`, `scripts.backtest_winner 1000` | ledger assertion; PREREGISTRATION results |
| `pgasim/live/*` | the engine on one event (`HistoricalFeed` + `Engine`, see `scripts/build_playback.py`), then `scripts.build_playback 2026` | ledger assertion; replay test-half G vs H2 |
| `ui/desk.html` | serve `ui/` locally (`python -m scripts.live run` or `http.server` after `scripts.live.prepare_ui()`) | no console errors, no horizontal scroll at 400 px |

## Where bugs are most likely (review priorities)

1. **Look-ahead**: anything comparing times (`done_time`, `tee_time`, candle `time` is the *end*
   of its hour), alive / cut logic, settlement timing.
2. **Settlement and money**: `Book.trade` / `settle`, `fee` (Kalshi rounds up per order),
   dead-heat payouts (1/N rounded down), `Engine._settle` and `_round_payouts`, bankroll
   compounding across rounds.
3. **Market <-> player mapping**: name matching (KNOWN_ISSUES #1), Kalshi event <-> ESPN event
   (#4), unquoted players distorting de-vigs (#2).
4. **Duplicated logic drifting apart** (ARCHITECTURE, last section).
5. **Statistical protocol**: bootstraps must resample events (or event-rounds), not snapshots;
   log-loss floors and renormalisation over *alive* players; fits only on fit halves.
6. **pandas pitfalls already met here**: NaN propagating through cumulative sums (a past bug
   corrupted 391 events), `None` becoming `NaN` in mixed columns, duplicated column labels after
   name mapping, timezone-naive vs aware timestamps.

## Conventions

* Library code in `pgasim/`; entry points in `scripts/` with a module docstring giving usage and
  outputs; run as `python -m scripts.<name>` from the repo root.
* Raw data only through `pgasim.http` (`cached`, atomic writes). Processed tables are parquet in
  `data/processed/`; scratch outputs in `data/tmp/` (git-ignored).
* Docs are plain, specific and numeric; each result names the script that produces it.
* Commit messages: what changed and why; no model identifiers in commits or docs.

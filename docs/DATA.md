# Data sources and tables

Row counts below are from the tables rebuilt on 2026-12-05 (OTHER-hole par recovery, candle price
columns, event mapping), counted from `data/processed/*.parquet` (written by `pgasim.data.build`
and `pgasim.markets.build`). Against the 2026-11-28 counts only the DP World Tour moved (630 -> 631
events, one 2027-season event; 253k -> 254k rounds); PGA Tour and Korn Ferry counts are unchanged
at this precision.

All raw responses are cached as gzip JSON under `data/raw/<source>/` and committed (except DataGolf,
see below), so every processed table can be rebuilt offline:

```bash
python -m scripts.fetch_espn 2010 2027          # ESPN PGA Tour: calendars, leaderboards, hole-by-hole
python -m scripts.fetch_espn 2010 2026 eur      # DP World Tour (also ntw = Korn Ferry, liv = LIV 2022+)
python -m scripts.fetch_kalshi meta             # Kalshi series, events, markets
python -m scripts.fetch_kalshi candles 60 winner,top5,top10,top20,make_cut,h2h,r1_lead,r2_lead,r3_lead
python -m scripts.fetch_owgr                    # world ranking history (needs results.parquet)
python -m scripts.fetch_weather                 # course coordinates + hourly weather
python -m pgasim.data.build [eur|ntw|liv]       # -> data/processed/{events,results,rounds,holes}[_league]
python -m pgasim.markets.build                  # -> data/processed/kalshi_*
```

Every processed table, its columns and the script that writes it are listed in
docs/ARCHITECTURE.md. Sizes (2026-12-05, `du`): raw ESPN 78 MB (all tours), raw Kalshi 166 MB,
raw OWGR 27 MB, committed processed tables 112 MB, UI playback 12 MB. Kalshi tables: 54 series,
4,106 events, 79,131 markets, 3.43M hourly candles. `snapshots_1h`: 2,620,440 rows, 487 events.

**T1 timing-sensitivity files.** A run with `PGASIM_TIMING=median3` (or `PGASIM_TIMING_ANCHORS=0`)
writes every table derived from the hole times with a `_median3` (`_noanchors`) suffix. The large
intermediates `sim_v2_probs_2016_2026_median3` (32 MB), `snapshots_1h_median3`,
`market_panel_1h_median3` and `audit_market_vs_b0_median3` are **not committed**; rebuild them
with `PGASIM_TIMING=median3 python -m scripts.build_snapshots`, then `scripts.eval_sim 2016 2026`
and `scripts.audit_markets` under the same variable. The small outputs that the docs quote are
committed: `h2_backtest_1000_median3`, `h3_backtest_1000_median3` and
`round_leader_vs_market_2026_median3` (from `eval_round_leader 2026 2026 hourly`,
`compare_round_leader` and the two backtests under the same variable). The execution
sensitivities (`_strict`, `_slip1`, `_guard3`) and the suspect-round exclusion (`_xs`) of the
backtests are small and committed (docs/ARCHITECTURE.md, scripts table).

Re-running a fetch only requests what is not cached yet (each response is written atomically),
so every fetch is restartable. For long runs on the cloud session, wrap the command so `data/` is
committed and pushed every N minutes and an interruption loses at most N minutes:

```bash
scripts/checkpointed.sh 10 python3 -m scripts.fetch_kalshi candles 60 winner
```

## ESPN (unofficial public JSON, free)

| Endpoint | Used for |
|---|---|
| `site.api.espn.com/.../golf/pga/scoreboard?dates=YYYY` | season calendar (event ids, start/end dates) |
| `.../scoreboard?dates=YYYYMMDD` | every event in play that day (both events in opposite-field weeks), **hole-by-hole strokes for every player**, holes in the order played |
| `site.web.api.espn.com/.../golf/leaderboard?league=pga&event=ID` | final status (finish / CUT / MDF), positions, earnings, **tee time of every round**, courses with per-hole par and yardage, number of rounds, cut round, scoring system |

What was verified (2026-11-28, `python -m pgasim.data.build`):

| Seasons | Events | Hole-by-hole | Tee times |
|---|---|---|---|
| 2010-2015 | 38-49 per season | yes, ~99 % of rounds complete | **no** (< 10 %) |
| 2016-2026 | 36-55 per season | yes | yes (98-100 %) |

* 773 events in total (768 stroke play), 97k player-events, 308k player-rounds, 5.5M holes.
* Per-hole par is derived from ESPN's per-hole "score to par" (`strokes - relative`), so it is right
  on multi-course events too. Hole totals equal the leaderboard round score for 97-99.6 % of rounds;
  the rest are mostly withdrawals and unfinished rounds.
* **Starting tee** (1 or 10) is the first hole listed for each round. Playoff holes are rounds
  flagged `is_playoff` (period 5).
* **Withdrawals and DQs are not labelled**: ESPN reports them as CUT or as finishers with fewer
  rounds. Detect them from rounds with fewer than 18 holes in a completed event.
* Team and match-play events (Zurich pairs, match play, Ryder/Presidents Cup, exhibitions) have no
  individual stroke-play competition and are skipped.
* **No per-hole timestamps.** Historical time-based snapshots need hole completion times estimated
  from the tee time (a causality risk; validate against live recordings).
* Early-season cut fields (`cut_round`, `cut_count`) are unreliable before ~2016; derive the cut
  from player statuses instead.

## Other tours on ESPN (same endpoints, league slug `eur`, `ntw`, `liv`)

Cached under `data/raw/espn_<league>/`, processed into `*_<league>.parquet`. ESPN player ids are
shared across tours, so the ratings pool all of them (docs/MODEL.md 1).

| League | Seasons | Events | Rounds | Hole-by-hole |
|---|---|---|---|---|
| `eur` DP World Tour | 2010-2027 | 631 | 254k | no (round scores only) |
| `ntw` Korn Ferry Tour | 2010-2026 | 439 | 194k | yes |
| `liv` LIV Golf | 2022-2026 | 62 | 10k | no (round scores only) |

## OWGR (owgr.com public JSON, free)

`apiweb.owgr.com/api/owgr/...`: the current ranking list (`rankings/getRankings`), player search
(`search/getSearchPlayers`) and weekly history per player (`playerprofile/getPlayerRankingHistory`,
weekly rank and points average back to the player's first ranked week). `scripts/fetch_owgr.py`
matches every PGA Tour player since 2014 by name: 2,152 of 2,470 matched (313 not found, 5
ambiguous), 1.4M weekly rows. Dates come in mixed formats (`2026-11-22`, `1/1/2023`).

## Kalshi (public market data, no auth)

* `GET /series/{s}`, `/events?series_ticker=`, `/markets?event_ticker=` and
  `/historical/markets?event_ticker=`. Markets settled before `/historical/cutoff`
  (2026-09-28 at the time of writing) are only under `/historical/*`.
* Candles: `/historical/markets/{t}/candlesticks` (settled before the cutoff) or
  `/series/{s}/markets/{t}/candlesticks`; `period_interval` 1, 60 or 1440 minutes. The two return
  different field names (`close` / `volume` vs `close_dollars` / `volume_fp`); the parser accepts
  both. The batch endpoint `/markets/candlesticks?market_tickers=...` (max 10,000 candles per
  request) works only for markets after the cutoff.
* **Rate limits:** from this cloud session Kalshi returns 429 at as little as ~2 requests/s on the
  candle endpoints (the egress IP is probably shared), so one fetch process with a shared throttle
  is used. Expect ~1.5 markets/s.
* Prices are dollars as strings; contracts can be fractional (`*_fp`). The tick size changed from
  1c everywhere (`linear_cent`) to **0.1c below 10c and above 90c** (`tapered_deci_cent`) in 2026.
* Fees: `KXPGATOUR` and the majors series (`KXPGA`, `KXUSOPEN`, `KXTHEOPEN`) are
  `quadratic_with_maker_fees`; top-N, make cut, matchups and round markets are plain `quadratic`.
* PGA Tour series used are listed in `pgasim/markets/kalshi.py` (`PGA_SERIES`), from a listing of
  every Golf-tagged series on 2026-11-28.
* **Candle coverage:** winner markets all; top-N, make cut, head-to-head and round leaders only
  where more than 100 contracts traded (`MIN_VOLUME` in `scripts/fetch_kalshi.py`), about 99 % of
  their volume. Thin markets therefore have no historical quotes (docs/KNOWN_ISSUES.md #3).
* **Settlement rules that matter:** top-N "including ties" pays every tied player in full; round
  leader ties pay 1/N (rounded down to the cent); a player who withdraws before teeing off
  resolves No (winner, round leader) or at fair value (finishing position, make cut, matchups).
* **Player names differ from ESPN** (Matt / Matthew, Højgaard / Hojgaard, suffixes, initials):
  use `pgasim.names.match` (docs/KNOWN_ISSUES.md #1).

## DataGolf (public pages only; never committed)

DataGolf's terms allow personal, non-commercial use and forbid redistribution; this repository is
public. Without the paid API only the **current week** is visible: the pre-tournament predictions
page (win / top 5/10/20 / make cut for every player) and the skill-ratings page (strokes gained by
category) embed their data in the HTML. History (rounds, archived predictions and odds) is behind
the API and is not scraped.

`python -m scripts.snapshot_datagolf` saves both pages to `data/raw/datagolf/` (git-ignored). Run it
weekly on the always-on machine to build a private benchmark history.

## Open-Meteo (free)

Historical hourly weather (`archive-api.open-meteo.com`) at each event's host course, 2016+.
Course towns are geocoded with Open-Meteo's geocoding API (161 of 167 automatically, 6 by
hand-entered coordinates in `pgasim/data/weather.py`). Output: `courses.parquet` and
`weather_hourly.parquet` (501 events). Not used by any model yet.

## Live recordings (user's machine only)

`pgasim/live/recorder.py` writes ESPN scoreboards and leaderboards and Kalshi top-of-book and
order books under `data/live/<espn event id>/` (git-ignored, ~20 MB per tournament day). Layout
and frequencies: docs/LIVE.md.

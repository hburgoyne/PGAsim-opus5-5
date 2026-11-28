# Data sources and tables

All raw responses are cached as gzip JSON under `data/raw/<source>/` and committed (except DataGolf,
see below), so every processed table can be rebuilt offline:

```bash
python -m scripts.fetch_espn 2010 2027          # ESPN calendars, leaderboards, hole-by-hole
python -m scripts.fetch_kalshi meta             # Kalshi series, events, markets
python -m scripts.fetch_kalshi candles 60 winner,top5,top10,top20,make_cut,h2h
python -m pgasim.data.build                     # -> data/processed/{events,results,rounds,holes}
python -m pgasim.markets.build                  # -> data/processed/kalshi_*
```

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

## DataGolf (public pages only; never committed)

DataGolf's terms allow personal, non-commercial use and forbid redistribution; this repository is
public. Without the paid API only the **current week** is visible: the pre-tournament predictions
page (win / top 5/10/20 / make cut for every player) and the skill-ratings page (strokes gained by
category) embed their data in the HTML. History (rounds, archived predictions and odds) is behind
the API and is not scraped.

`python -m scripts.snapshot_datagolf` saves both pages to `data/raw/datagolf/` (git-ignored). Run it
weekly on the always-on machine to build a private benchmark history.

## Open-Meteo (free)

Historical and forecast hourly weather by coordinates (`archive-api.open-meteo.com`), verified
reachable. Course coordinates still need geocoding (ESPN gives city / state).

# Live recorder, paper trading and the desk UI

Everything here is **paper trading**: the engine prints and records orders; nothing is sent to
Kalshi. It runs on the always-on machine (the cloud session stops background work when idle).

## One-time setup

```bash
git clone <this repo> && cd PGAsim-opus5-5
python -m pip install -e .          # numpy, pandas, pyarrow, requests, scipy
```

Python 3.11+. No API keys are needed: ESPN, Kalshi market data and OWGR are public.

## Each tournament week

1. **Monday-Wednesday: refresh the data** (results on all four tours, processed tables, world
   rankings, this week's DataGolf snapshot):

   ```bash
   python -m scripts.live prep
   ```

2. **From Wednesday evening until Sunday night: run the desk.**

   ```bash
   python -m scripts.live run
   ```

   Then open http://localhost:8765/ . The recorder polls ESPN and Kalshi every 60 s, the engine
   updates every minute, and the page refreshes itself every 30 s. BUY / SELL alerts are also
   printed in the terminal. Stop with Ctrl-C; restarting resumes the full paper state (books with
   ledgers, pending orders, settled rounds, alerts) from `data/live/<event>/engine_state.pkl`;
   if that file cannot be read the engine does not start for that event (it never silently
   restarts from $1,000).

   `python -m scripts.live record` records without running the model (useful on a weak machine).

3. **After the event: make it replayable.**

   ```bash
   python -m scripts.live replay data/live/<espn event id>
   ```

   writes `data/playback/live_<id>.json`, which the desk opens with *Open state file*.

## What gets recorded

`data/live/<espn event id>/`:

| Folder | Content | Frequency |
|---|---|---|
| `scoreboard/` | ESPN hole-by-hole for every player | every poll (60 s) |
| `leaderboard/` | ESPN status (cut, WD), tee times, course pars | every 5th poll |
| `kalshi/` | top of book (bid, ask, sizes, last, volume, result) for every open winner, round-leader, top-5/10/20 and make-cut market of the tournament | every poll |
| `orderbook/` | full order books for the 25 highest-priced markets of each of those events | every 5th poll |
| `state.json` | the engine's latest state (what the UI shows) | every minute |
| `engine_state.pkl` | full engine state, written atomically; used to resume after a restart | every minute |
| `paper_state.json` | readable summary: paper bankroll, settled books, all alerts | every minute |

The recorder keeps polling a finished event (ahead of any other event, opposite-field weeks
included) until Kalshi has posted a result for every winner and round-leader market, and records
a leaderboard whenever ESPN's state changes, so the books can settle.

About 20 MB per tournament day, git-ignored. **Back the folder up**: these recordings are the
forward test (H2b in `docs/PREREGISTRATION.md`) and the only data with real hole timing and order
books.

## How the engine decides (same rules as the backtest, H2)

* Hole times are when the recorder first saw each score (real timing, unlike the historical
  estimates).
* Decisions only inside H2's window (from 1 h before the round's first tee time to 11 h after
  it) and only while some alive player still has holes left in the round; no trading when the
  simulator returns no value for an alive player.
* Round-leader market of the round in play (or about to start): blend = Kalshi de-vigged mid
  and hole simulator (weight 0.623 on the simulator); orders when the blend beats the quote by
  at least 1c after Kalshi's fee; 0.25 multi-outcome Kelly; at most 50 % of the bankroll in
  open positions (pending orders count); sells when the edge flips.
* An order is a limit at the current quote. It is marked filled only if a later recording within
  60 minutes shows the market at or through the limit, for at most the size shown there (orders
on the same market share it). In replays (`HistoricalFeed`) the cap is 25 % of the next
hour's volume, shared the same way. Replay decisions are on the hour, while the backtest
decides at its snapshot times (tee time - 1 h, then hourly snapshots): the two decision sets
differ slightly, so replay and backtest G are not expected to match exactly.
* The bankroll compounds only when a round settles (tied leaders pay 1/N).
* No trading on a market at a moment when players without a matched Kalshi market hold more than
  3 % of the model's probability (their absence distorts the de-vigged prices).
* Winner markets have a separate shadow book with the same rules (that test, H3, failed; it is
  shown for information).

## The desk UI

The same page (`ui/desk.html`) runs in three ways:

* **Live** at http://localhost:8765/ while `scripts.live run` is running.
* **Playback** of every 2026 event with round-leader markets, replayed through the same engine
  from the historical data (published as an artifact, or locally from `data/playback/`; rebuild
  with `python -m scripts.build_playback 2026`).
* **Open state file**: drag in a `state.json` from a live run or a `data/playback/*.json` file.

Columns: Kalshi = de-vigged mid; Blend = the trading signal (grey italic with * = no Kalshi
quote, simulator value only, no signal); Edge = blend minus Kalshi in points. In live mode the
header shows STALE when the newest recording is more than 3 minutes old or polls fail; a live
state older than 6 h at start-up is ignored (playback opens instead). The replay's season chart includes the half of 2026 the blend was fitted on, so it
overstates what to expect.

## Not done yet

* Real order placement (deliberately absent).
* Head-to-head, 3-ball and top-N trading (the simulator can price them; no pre-registered rule).
* Alerts by phone or email (terminal and UI only).

## Data contract between the engine and the UI

`ui/desk.html` reads two JSON shapes (both produced by `pgasim/live/engine.py`, `Engine.render`):

**Live state** (`data/live/<id>/state.json`, copied to `ui/live_state.json`):

```
{ time, mode: "live", event: {id, name, season, rounds}, target_round (1-3 or null), final,
  players: [ {id, name, alive, to_par, holes, thru, today, round, skill,
              win, top10, make_cut,                # winner simulator
              win_mkt, win_blend,                  # Kalshi de-vigged, blend (null if no quote)
              rl_model, rl_market, rl_blend} ],    # round-leader of target_round (if any)
  bankroll, winner_bankroll,
  books: {R1|R2|R3|W: {start, cash, cost, yes: {ticker: n}, no: {ticker: n}, settled}},
  settled: {book: {pnl, R, bankroll_after, fills}},
  alerts: [ {time, book, text, status: open | filled N | expired} ],
  tickers: {ticker: player_id}, names: {player_id: name},
  history: [ {t, win: {player_id: p}} ] }
```

**Playback file** (`data/playback/<espn id>.json`, from `scripts/build_playback.py`):
`{id, name, season, code, cols, tickers, names, frames, alerts, history}` where each frame is
`{t, r, f, p, bank, wbank, books, settled}` and `p` is the top 30 alive players as arrays in the
order of `cols` (the same fields as `players` above). `data/playback/index.json` lists the events
with their settled books. The UI converts a live state into a one-frame playback file
(`fromLiveState` in `ui/desk.html`), so both render through the same code.

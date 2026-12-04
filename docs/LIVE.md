# Live recorder, paper trading and the desk UI

Running it on a laptop (start command, sleep, restarts, storage): **[`docs/LAPTOP.md`](LAPTOP.md)**.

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
   updates every minute, and the page refreshes itself every 30 s. Paper trades are decided once
   an hour per book, on the backtests' schedule (round leaders from 1 h before the round's first
   tee time to 11 h after it; winner markets while play is on). BUY / SELL alerts are also printed
   in the terminal. Stop with Ctrl-C; on restart the engine steps through everything recorded so
   far for the event (about 1-2 minutes per event day) to rebuild positions, settled rounds and the
   chart, then carries on live.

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
| `paper_state.json` | paper bankroll, settled books, all alerts | every minute |

About 0.5-0.8 GB per tournament week (estimate, docs/LAPTOP.md; measure with `python -m scripts.live size`), git-ignored. **Back the folder up**: these recordings are the
forward test (H2b in `docs/PREREGISTRATION.md`) and the only data with real hole timing and order
books.

## How the engine decides (same rules as the backtest, H2)

* Hole times are when the recorder first saw each score (real timing, unlike the historical
  estimates).
* Round-leader market of the round in play (or about to start): blend = Kalshi de-vigged mid
  and hole simulator (weight 0.623 on the simulator); orders when the blend beats the quote by
  at least 1c after Kalshi's fee; 0.25 multi-outcome Kelly; at most 50 % of the bankroll in
  open positions; sells when the edge flips.
* An order is a limit at the current quote. It is marked filled only if a later recording within
  60 minutes shows the market at or through the limit, for at most the size shown there.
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
  with `python -m scripts.build_playback 2026 --rebuild`).
* **Open state file**: drag in a `state.json` from a live run or a `data/playback/*.json` file.

Columns: Kalshi = de-vigged mid; Blend = the trading signal; Edge = blend minus Kalshi in
points. The replay's season chart includes the half of 2026 the blend was fitted on, so it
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
  books: {R1|R2|R3|W: {start, cash, cost, yes: {ticker: n}, no: {ticker: n},
                      entry: {yes: {ticker: avg price paid}, no: {...}}, settled}},
  settled: {book: {pnl, R, bankroll_after, fills}},
  alerts: [ {time, book, text, status: open | filled N | expired} ],
  tickers: {ticker: player_id}, names: {player_id: name},
  history: [ {t, win: {player_id: p},             # top 12 by win probability
              pos: {ticker: [Kalshi YES mid, blend]}} ] }   # open positions (chart "My positions")
```

**Playback file** (`data/playback/<espn id>.json`, from `scripts/build_playback.py`):
`{id, name, season, code, cols, tickers, names, frames, alerts, history}` where each frame is
`{t, r, f, p, bank, wbank, books, settled}` and `p` is the top 30 alive players as arrays in the
order of `cols` (the same fields as `players` above). `data/playback/index.json` lists the events
with their settled books. The UI converts a live state into a one-frame playback file
(`fromLiveState` in `ui/desk.html`), so both render through the same code.

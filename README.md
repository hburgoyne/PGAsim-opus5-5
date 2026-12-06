# PGA Tour win-probability simulator and Kalshi experiment

Live PGA Tour tournament state -> every player's win / top-N / make-cut / round-leader probability
in a trading-style UI, and a test of whether it beats Kalshi's golf markets by enough to trade.
Sister project of an F1 experiment; the plan and lessons carried over are in
[`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md).

**Agents and reviewers: start with [`CLAUDE.md`](CLAUDE.md).**

## Where things stand (2026-11-29)

| Phase | Result | Document |
|---|---|---|
| 0. Market audit | Go. Kalshi winner markets trade ~$4.5M per event in 2026 and are good: 8-10 % lower log loss than a naive leaderboard baseline. No model-free edge (H1 failed). | [`docs/MARKET_AUDIT.md`](docs/MARKET_AUDIT.md) |
| 1. Data | ESPN hole-by-hole 2010-2026 (PGA Tour, Korn Ferry) and round scores (DP World, LIV), OWGR history, weather, Kalshi metadata and hourly candles. | [`docs/DATA.md`](docs/DATA.md) |
| 2. Model | *Figures pending the 2026-12-05 re-run (T1 timing, rebuilt tables).* Causal skill ratings (all tours + OWGR prior), winner simulator, hole-by-hole round simulator. Winner: about level with Kalshi; blend +0.07 nats, not significant vs the sharpened-market placebo. **Round leaders: blend beats the sharpened market by 0.078 nats out of sample (CI +0.03 .. +0.14).** | [`docs/MODEL.md`](docs/MODEL.md) |
| 3. Strategy | *Figures pending the 2026-12-05 re-run (H2c / H3c execution, T1 timing; reported with and without suspect rounds).* Pre-registered backtests: round leaders +1.4-1.9 % per round on the test half but CI includes 0 (H2 narrowly failed); winner markets failed (H3: +2.9 % per event, CI -0.2 .. +6.8 %, re-scored 2026-11-29). Exploratory: NO-side split pending the re-run; a model-free longshot fade loses (H4 registered forward). | [`docs/PREREGISTRATION.md`](docs/PREREGISTRATION.md) |
| 4. Live | Recorder, paper-trading engine (H2 rules, bankroll compounds per settled round) and desk UI with 2026 playback. The desk's season card (one paper account over 2026, `scripts.build_season`) is an **exploratory replay, not a test**; the 2026 test half is spent (PREREGISTRATION amendments, 2026-12-05). Recording live from the 2026 Hero World Challenge (H2b forward test); decisions hourly on the backtests' schedule (amended 2026-12-04). | [`docs/LIVE.md`](docs/LIVE.md) |

Code map, data flow, tables and the full rebuild order: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Known weaknesses and open items: [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md).

## Quick start

```bash
python -m pip install -e .          # Python 3.11+: numpy, pandas, pyarrow, requests, scipy
python -m pytest -q tests
python -m scripts.live run          # live desk at http://localhost:8765/ (tournament weeks)
```

Recording the forward tests on a laptop: [`docs/LAPTOP.md`](docs/LAPTOP.md).

### Recorder cheat sheet (macOS, launchd)

These assume a venv in `.venv/` and a LaunchAgent at
`~/Library/LaunchAgents/com.pgasim.recorder.plist` (set up per machine, not in the repo) that runs
`caffeinate -is .venv/bin/python -u -m scripts.live run` with `KeepAlive`. launchd cannot read
`~/Documents`, `~/Desktop` or `~/Downloads`, so keep the clone elsewhere (e.g. `~/Code`).

```bash
# start
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.pgasim.recorder.plist
# stop (killing the process is not enough: launchd restarts it)
launchctl bootout gui/$(id -u)/com.pgasim.recorder
# status
launchctl print gui/$(id -u)/com.pgasim.recorder | grep -E "state =|pid ="
tail -20 data/live/recorder.log            # desk: http://localhost:8765/
# disk used by recordings
.venv/bin/python -m scripts.live size
# weekly prep (Mon-Wed); the stash drops last week's prep output so the pull applies cleanly
git stash -u && git pull && git stash drop; .venv/bin/python -m scripts.live prep
# back up after each event (data/live/ is git-ignored and the only copy)
rsync -a data/live/ ~/Library/Mobile\ Documents/com~apple~CloudDocs/PGAsim-live/
```

All raw API responses are committed under `data/raw/` (except DataGolf, whose terms forbid
redistribution), so every table and result can be rebuilt offline; see docs/ARCHITECTURE.md.
Nothing in this repository places real orders.

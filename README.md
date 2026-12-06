# PGA Tour win-probability simulator and Kalshi experiment

Live PGA Tour tournament state -> every player's win / top-N / make-cut / round-leader probability
in a trading-style UI, and a test of whether it beats Kalshi's golf markets by enough to trade.
Sister project of an F1 experiment; the plan and lessons carried over are in
[`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md).

**Agents and reviewers: start with [`CLAUDE.md`](CLAUDE.md).**

## Where things stand (2026-12-05)

| Phase | Result | Document |
|---|---|---|
| 0. Market audit | Go. Kalshi winner markets trade ~$4.6M per event in 2026 and are good: 10-14 % lower log loss than a naive leaderboard baseline (re-run 2026-12-05). No model-free edge (H1 failed). | [`docs/MARKET_AUDIT.md`](docs/MARKET_AUDIT.md) |
| 1. Data | ESPN hole-by-hole 2010-2026 (PGA Tour, Korn Ferry) and round scores (DP World, LIV), OWGR history, weather, Kalshi metadata and hourly candles. | [`docs/DATA.md`](docs/DATA.md) |
| 2. Model | Causal skill ratings (all tours + OWGR prior), winner simulator, hole-by-hole round simulator. Re-scored 2026-12-05 with the T1 hole timing and rebuilt tables. Winner: level with Kalshi; blend +0.013 nats over the market (CI -0.030 .. +0.061), +0.001 over the sharpened-market placebo (was +0.07 / +0.06 before T1). **Round leaders: blend beats the sharpened market by 0.052 nats on the test half (CI +0.010 .. +0.095)** (was 0.078), with the simulator weight refitted to 0.18 (exploratory; the registered strategy keeps 0.623). | [`docs/MODEL.md`](docs/MODEL.md) |
| 3. Strategy | Pre-registered backtests, re-scored 2026-12-05 with corrected execution and hole timing (H2c / H3c): **round leaders failed** (test half -2.07 % per round at $1k, CI -4.33 .. +0.25 %, below the market-only placebos; first scored +1.4 %, H2 narrowly failed); **winner markets failed** (hold -3.31 %, take profit -4.08 % per event, CIs below 0). Same verdicts without the suspect rounds and under the strict / +1c / 3 %-guard / median+3 min sensitivities. Exploratory NO / YES split re-run: neither side earns; a model-free longshot fade loses (H4 registered forward). | [`docs/PREREGISTRATION.md`](docs/PREREGISTRATION.md) |
| 4. Live | Recorder, paper-trading engine (H2 rules, bankroll compounds per settled round) and desk UI with 2026 playback. The desk's season card (one paper account over 2026, `scripts.build_season`) is an **exploratory replay, not a test** (0.59x over 2026: fit 0.95x, test 0.62x); the 2026 test half is spent (PREREGISTRATION amendments, 2026-12-05). Recording live from the 2026 Hero World Challenge (H2b forward test); decisions hourly on the backtests' schedule (amended 2026-12-04). | [`docs/LIVE.md`](docs/LIVE.md) |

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

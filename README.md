# PGA Tour win-probability simulator and Kalshi experiment

Live PGA Tour tournament state -> every player's win / top-N / make-cut / round-leader probability
in a trading-style UI, and a test of whether it beats Kalshi's golf markets by enough to trade.
Sister project of an F1 experiment; the plan and lessons carried over are in
[`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md).

**Agents and reviewers: start with [`CLAUDE.md`](CLAUDE.md).**

## Where things stand (2026-11-28)

| Phase | Result | Document |
|---|---|---|
| 0. Market audit | Go. Kalshi winner markets trade ~$4.6M per event in 2026 and are good: 8-10 % lower log loss than a naive leaderboard baseline. No model-free edge (H1 failed). | [`docs/MARKET_AUDIT.md`](docs/MARKET_AUDIT.md) |
| 1. Data | ESPN hole-by-hole 2010-2026 (PGA Tour, Korn Ferry) and round scores (DP World, LIV), OWGR history, weather, Kalshi metadata and hourly candles. | [`docs/DATA.md`](docs/DATA.md) |
| 2. Model | Causal skill ratings (all tours + OWGR prior), winner simulator, hole-by-hole round simulator. Winner: about level with Kalshi; blend +0.075 nats, not significant vs the sharpened-market placebo. **Round leaders: blend beat the sharpened market by 0.078 nats out of sample (CI +0.03 .. +0.14); re-scored after the 2026-11-28 review fixes (exploratory: that test half had been seen) +0.082 (CI +0.04 .. +0.14). With hole times delayed up to an hour (weight refitted) the gain shrinks but stays positive (+0.04 at 60 min), and markets react to big holes within ~10-20 min of the estimated times, so it is mostly not look-ahead; but the trading profit is gone after a 15-minute delay (MODEL.md 3c).** | [`docs/MODEL.md`](docs/MODEL.md) |
| 3. Strategy | Pre-registered backtests: round leaders +1.4-1.9 % per round on the test half but CI includes 0 (H2 narrowly failed; +1.5 % in the exploratory re-run after the 2026-11-28 review fixes); winner markets failed (H3); lesser-known contenders at 3-10c are over-priced, not under-priced (H4 failed, -27 %). H2b (live, real timestamps) is the only independent test left. | [`docs/PREREGISTRATION.md`](docs/PREREGISTRATION.md) |
| 4. Live | Recorder, paper-trading engine (H2 rules and window, bankroll compounds per settled round, state survives restarts) and desk UI with 2026 playback. Not yet run on a live event. | [`docs/LIVE.md`](docs/LIVE.md) |

Code map, data flow, tables and the full rebuild order: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
Known weaknesses and open items: [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md).

## Quick start

```bash
python -m pip install -e .          # Python 3.11+: numpy, pandas, pyarrow, requests, scipy
python -m pytest -q tests
python -m scripts.live run          # live desk at http://localhost:8765/ (tournament weeks)
```

All raw API responses are committed under `data/raw/` (except DataGolf, whose terms forbid
redistribution), so every table and result can be rebuilt offline; see docs/ARCHITECTURE.md.
Nothing in this repository places real orders.

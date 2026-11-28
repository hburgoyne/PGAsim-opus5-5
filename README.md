# PGA Tour live win-probability simulator

Live PGA Tour tournament state -> every player's win / top-N / make-cut probability (plus what-if
scenarios) in a trading-style UI, and a test of whether it beats Kalshi's golf markets by enough to
trade.

* **Plan and decisions:** [`docs/PROJECT_BRIEF.md`](docs/PROJECT_BRIEF.md) (lessons from the F1
  sister project, section 5 = decisions, section 6 = corrections).
* **Phase 0 result:** [`docs/MARKET_AUDIT.md`](docs/MARKET_AUDIT.md) - go for modelling; the market
  is liquid and good (beats a naive leaderboard baseline by 19 %), no model-free edge found.
* **Model:** [`docs/MODEL.md`](docs/MODEL.md) - winner simulator about level with Kalshi (blend +0.07 nats on 2026, not significant vs the placebo); **round-leader markets: blend beats the sharpened market by 0.078 nats out of sample (CI +0.03 .. +0.14)**; the pre-registered trading backtest on them made +1.4-1.9 % per event-round on the test half but its CI includes zero (H2 failed narrowly; forward test H2b registered).
* **Data:** [`docs/DATA.md`](docs/DATA.md) - ESPN hole-by-hole 2010-2026, Kalshi, Open-Meteo.
* **Live desk:** [`docs/LIVE.md`](docs/LIVE.md) - recorder, paper-trading engine and the desk UI (`python -m scripts.live run`, then http://localhost:8765/).
* **Pre-registered tests:** [`docs/PREREGISTRATION.md`](docs/PREREGISTRATION.md).

```bash
pip install -e .                         # numpy, pandas, pyarrow, requests, scipy
python -m pgasim.data.build              # rebuild ESPN tables from data/raw
python -m pgasim.markets.build           # rebuild Kalshi tables
python -m scripts.build_snapshots        # hourly causal player states
python -m scripts.audit_markets          # market audit tables
python -m pytest -q tests
```

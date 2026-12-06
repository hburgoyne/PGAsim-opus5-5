"""Exploratory (not a registered test): how much of the H2 / H3 P&L comes from YES vs NO trades,
and what one-sided variants of the same rules would have done.

Both test halves were already seen for H2 and H3, so every number here is descriptive.

1. Attribution: the registered two-sided backtest (sides='both'), with each event-round's P&L
   split by the side of the contract (buys, sells and settlements of YES vs NO), as % of bankroll;
   the $1 of each redeemed YES + NO pair goes half to each side (`side_pnl`, as Engine._settle;
   column pnl_pair holds the redemptions), so pnl_yes + pnl_no = R.
2. Counterfactual: identical rules but new purchases restricted to YES only or NO only
   (multi-outcome Kelly re-solved with only that side allowed).

Signals: blend (the registered one), market itself (de-vigged mid: model-free, so a NO-only run
is a pure favourite-longshot fade), simulator alone. Exit rule: hold / edge-flip (H2, H3).

usage: python -m scripts.explore_side_split [bankroll]
Outputs data/processed/side_split_{bankroll}.parquet (one row per market x signal x sides x
event-round) and prints the summary tables used in docs/PREREGISTRATION.md (H2/H3 exploratory).
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.markets.backtest import side_pnl
from pgasim.markets.kalshi import PGA_SERIES
from scripts import backtest_round_leader as h2
from scripts import backtest_winner as h3

P = REPO / "data" / "processed"
SIGNALS = ("blend", "market", "sim")
SIDES = ("both", "yes", "no")


def _data(market: str):
    if market == "leader":
        d = h2.signals(pd.read_parquet(tagged(P / "round_leader_vs_market_2026.parquet")))
        c = pd.read_parquet(P / "kalshi_candles_60m.parquet",
                            filters=[("series", "in", ["KXPGAR1LEAD", "KXPGAR2LEAD", "KXPGAR3LEAD"])])
        d["half"] = np.where(d.start >= h2.SPLIT, "test", "fit")
        keys = ["event_id", "target"]
    else:
        d = h3.signals(h3.panel(), h3.W_BLEND, h3.K_SHARP)
        series = [s for s, k in PGA_SERIES.items() if k == "winner"]
        c = pd.read_parquet(P / "kalshi_candles_60m.parquet", filters=[("series", "in", series)])
        c = c[c.ticker.isin(d.ticker.dropna().unique())]
        d["half"] = np.where(d.season == 2026, "test", "fit")
        keys = ["event_id"]
    return d, c, keys


def job(args):
    market, sig, sides, bankroll = args
    d, c, keys = _data(market)
    rows = []
    for k, x in d.groupby(keys):
        R, book = h2.run_round(x, c, sig, bankroll, "flip", sides)
        L = pd.DataFrame(book.ledger, columns=["t", "m", "side", "action", "n", "price", "fee", "cash"])
        pnl = side_pnl(book.ledger)     # redeemed YES + NO pairs: half to each side
        buys = L[L.action == "buy"]
        rows.append(dict(market=market, signal=sig, sides=sides, key=str(k), half=x.half.iloc[0], R=R,
                         pnl_yes=pnl["yes"] / bankroll, pnl_no=pnl["no"] / bankroll,
                         pnl_pair=pnl["pair"] / bankroll,
                         buys_yes=int((buys.side == "yes").sum()), buys_no=int((buys.side == "no").sum()),
                         staked_yes=float(-buys[buys.side == "yes"].cash.sum()),
                         staked_no=float(-buys[buys.side == "no"].cash.sum()),
                         fees=float(L.fee.sum()) if len(L) else 0.0))
    print(market, sig, sides, "done", flush=True)
    return rows


def ci(v, rng, n=5000):
    v = np.asarray(v)
    bs = [rng.choice(v, len(v)).mean() for _ in range(n)]
    return np.percentile(bs, 2.5), np.percentile(bs, 97.5)


def main(bankroll: float) -> None:
    jobs = [(m, s, sd, bankroll) for m in ("leader", "winner") for s in SIGNALS for sd in SIDES]
    with ProcessPoolExecutor(4) as ex:
        t = pd.DataFrame([r for rows in ex.map(job, jobs) for r in rows])
    t["G"] = np.log1p(t.R)
    t.to_parquet(tagged(P / f"side_split_{int(bankroll)}.parquet"), index=False)
    rng = np.random.default_rng(0)
    print(f"\nbankroll ${bankroll:,.0f}; G = mean ln(1+R) per event-round (leader) / event (winner)")
    print("\n1. Attribution of the two-sided runs (mean P&L per unit, % of bankroll; CI over units)")
    for (m, half, sig), g in t[t.sides == "both"].groupby(["market", "half", "signal"]):
        ly, hy = ci(g.pnl_yes, rng)
        ln, hn = ci(g.pnl_no, rng)
        print(f"{m:6s} {half:4s} {sig:7s} n={len(g):2d} R={100 * g.R.mean():+6.2f}%  "
              f"YES {100 * g.pnl_yes.mean():+6.2f}% [{100 * ly:+.2f}, {100 * hy:+.2f}] buys {g.buys_yes.mean():4.1f} "
              f"staked ${g.staked_yes.mean():5.0f}  |  NO {100 * g.pnl_no.mean():+6.2f}% [{100 * ln:+.2f}, {100 * hn:+.2f}] "
              f"buys {g.buys_no.mean():4.1f} staked ${g.staked_no.mean():5.0f}")
    print("\n2. One-sided variants (G, bootstrap 95% CI, without best unit)")
    for (m, half, sig, sd), g in t.groupby(["market", "half", "signal", "sides"]):
        lo, hi = ci(g.G, rng)
        print(f"{m:6s} {half:4s} {sig:7s} {sd:4s} n={len(g):2d} G={100 * g.G.mean():+6.2f}% "
              f"[{100 * lo:+.2f}, {100 * hi:+.2f}] w/o best {100 * g.G.drop(g.G.idxmax()).mean():+6.2f}% "
              f"traded {int(((g.buys_yes + g.buys_no) > 0).sum()):2d} staked ${(g.staked_yes + g.staked_no).mean():5.0f}")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 1000.0)

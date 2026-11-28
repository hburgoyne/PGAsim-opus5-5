"""Pre-registered test H1 (docs/PREREGISTRATION.md): buy every top-5 / top-10 contract at the ask
1 h before round 1, hold to settlement.

usage: python -m scripts.test_h1_topn
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pgasim.markets.audit import P, book_code, match_events, round_windows

DISCOVERY = {"AUCPBCS26", "BAC26", "BAOUC26", "BICA26", "BMC26", "BUBC26", "THRC26", "TOC26",
             "VIMO26", "WOWTC26"}
ORDER = 100


def fee_per_contract(p: float, c: int = ORDER) -> float:
    """Kalshi quadratic taker fee, rounded up to the cent per order, per contract."""
    return math.ceil(round(0.07 * c * p * (1 - p) * 100, 6)) / 100 / c


def main() -> None:
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet")
    mk = pd.read_parquet(P / "kalshi_markets.parquet")
    ev = pd.read_parquet(P / "events.parquet")
    rd = pd.read_parquet(P / "rounds.parquet")
    kev = pd.read_parquet(P / "kalshi_events.parquet")
    win = mk[mk.kind == "winner"]
    m = match_events(kev[kev.kind == "winner"], win, ev)
    m["code"] = m.event_ticker.map(book_code)
    rows = []
    for kind in ("top5", "top10"):
        for _, r in m.iterrows():
            mm = mk[(mk.kind == kind) & (mk.event_ticker.map(book_code) == r.code)]
            cc = c[c.ticker.isin(mm.ticker)]
            if mm.empty or cc.empty:
                continue
            w = round_windows(rd, r.espn_id)
            if w.empty or 1 not in set(w["round"]):
                continue
            t = w.set_index("round").start[1] - pd.Timedelta(hours=1)
            last = cc[cc.time <= t].sort_values("time").groupby("ticker").last()
            a = last.ask_close
            a = a[a.notna() & (a < 1)]
            if a.empty:
                continue
            yes = mm.set_index("ticker").result.reindex(a.index).eq("yes")
            fees = sum(fee_per_contract(p) for p in a)
            # exploratory (not the registered rule): whole last candle per ticker, usable quotes
            # only (as quote_grid: no placeholder listings with no bid and ask > 5c), at most 24 h old
            lr = cc[cc.time <= t].sort_values("time").groupby("ticker").tail(1).set_index("ticker")
            okq = (lr.ask_close < 1) & ~((lr.bid_close.fillna(0) <= 0) & (lr.ask_close > 0.05)) & \
                (lr.time >= t - pd.Timedelta(hours=24))
            a2 = lr.ask_close[okq & lr.ask_close.notna()]
            y2 = mm.set_index("ticker").result.reindex(a2.index).eq("yes")
            f2 = sum(fee_per_contract(p) for p in a2)
            rows.append(dict(kind=kind, event=r.code, season=2000 + int(r.code[-2:]),
                             set="discovery" if r.code in DISCOVERY else "test",
                             contracts=len(a), cost=a.sum(), payout=int(yes.sum()), fees=fees,
                             net=yes.sum() - a.sum() - fees,
                             contracts_usable=len(a2), net_usable=y2.sum() - a2.sum() - f2,
                             cost_usable=a2.sum()))
    t = pd.DataFrame(rows)
    rng = np.random.default_rng(0)
    for (kind, s), g in t.groupby(["kind", "set"]):
        bs = [rng.choice(g.net.to_numpy(), len(g)).mean() for _ in range(5000)]
        drop_best = g.net.drop(g.net.idxmax()).mean() if len(g) > 1 else float("nan")
        print(f"{kind:6s} {s:9s} events={len(g):3d} mean cost={g.cost.mean():.2f} "
              f"payout={g.payout.mean():.2f} fees={g.fees.mean():.2f} net={g.net.mean():+.3f} "
              f"CI=[{np.percentile(bs, 2.5):+.3f}, {np.percentile(bs, 97.5):+.3f}] "
              f"without best={drop_best:+.3f} return={g.net.sum() / g.cost.sum():+.1%}")
    print("\n[exploratory, not the registered rule] usable quotes only (no placeholders, <= 24 h old):")
    for (kind, s), g in t.groupby(["kind", "set"]):
        bs = [rng.choice(g.net_usable.to_numpy(), len(g)).mean() for _ in range(5000)]
        print(f"{kind:6s} {s:9s} events={len(g):3d} contracts={g.contracts_usable.mean():.1f} "
              f"(registered {g.contracts.mean():.1f}) net={g.net_usable.mean():+.3f} "
              f"CI=[{np.percentile(bs, 2.5):+.3f}, {np.percentile(bs, 97.5):+.3f}] "
              f"return={g.net_usable.sum() / g.cost_usable.sum():+.1%}")
    t.to_parquet(P / "h1_topn.parquet", index=False)


if __name__ == "__main__":
    main()

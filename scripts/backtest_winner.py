"""Pre-registered H3 / H3b backtest: trade Kalshi tournament-winner markets with the blend of the
market and winner simulator v2 (docs/PREREGISTRATION.md). Fit = 2025 events, test = 2026.

usage: python -m scripts.backtest_winner [bankroll] [--sensitivity strict|slip1|guard3] [--exclude-suspect]
Writes data/processed/h3_backtest_<bankroll>[_<sensitivity>][_xs].parquet. --exclude-suspect drops
the snapshot hours inside a T1 suspect round (first tee to round-leader close;
`pgasim.data.timing.suspect_mask`). Execution and universe as
in scripts/backtest_round_leader.py (H2c / H3c correction, docs/PREREGISTRATION.md).
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.markets.kalshi import PGA_SERIES
from scripts.audit_markets import _key
from scripts.backtest_round_leader import apply_sensitivity, out_name, parse_args, run_round, signals

P = REPO / "data" / "processed"
W_BLEND, K_SHARP = 0.698, 1.133          # fitted on 2025 (scripts/compare_market.py v2)


def panel() -> pd.DataFrame:
    sim = pd.read_parquet(tagged(P / "sim_v2_probs_2016_2026.parquet"))
    mk = pd.read_parquet(tagged(P / "market_panel_1h.parquet"))[["event_ticker", "event_id", "time", "player_id", "mid", "mkt"]]
    ok = pd.read_parquet(tagged(P / "audit_market_vs_b0.parquet"))
    mk = mk[mk.event_ticker.isin(ok[ok.winner_quoted > 0.9].event_ticker)]
    d = sim.merge(mk, on=["event_id", "time", "player_id"])
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    res = pd.read_parquet(P / "results.parquet")[["event_id", "player_id", "name"]]
    tk = []
    for et, eid in d[["event_ticker", "event_id"]].drop_duplicates().itertuples(index=False):
        a = kmk[kmk.event_ticker == et][["ticker", "yes_sub_title"]].assign(key=lambda z: _key(z.yes_sub_title))
        b = res[res.event_id == eid].assign(key=lambda z: _key(z.name))
        j = a.merge(b, on="key").drop_duplicates("ticker").drop_duplicates("player_id", keep=False)
        tk.append(j.assign(event_id=eid)[["event_id", "player_id", "ticker"]])
    d = d.merge(pd.concat(tk), on=["event_id", "player_id"], how="left")
    d["p"], d["y"], d["target"] = d.sim, d.won.astype(float), 0
    d["season"] = 2000 + d.event_ticker.str.extract(r"(\d{2})$")[0].astype(int)
    return d


def main(bankroll: float, sens: str = "", xs: bool = False) -> None:
    kw = apply_sensitivity(sens)
    d = panel()
    if xs:
        from pgasim.data.timing import suspect_mask, suspect_table
        bad = suspect_mask(d.event_id, d.time, suspect_table())
        print(f"suspect-round snapshot rows excluded: {bad.sum()} of {len(d)}")
        d = d[~bad]
    series = [s for s, k in PGA_SERIES.items() if k == "winner"]
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet", filters=[("series", "in", series)])
    c = c[c.ticker.isin(d.ticker.dropna().unique())]
    d = signals(d, W_BLEND, K_SHARP, candles=c)
    rows = []
    for exit_rule in ("flip", "converge"):
        for sig in ("blend", "market", "sharpened", "stale_blend", "sim"):
            for eid, x in d.groupby("event_id"):
                R, book = run_round(x, c, sig, bankroll, exit_rule, **kw)
                L = pd.DataFrame(book.ledger, columns=["t", "m", "side", "action", "n", "price", "fee", "cash"])
                rows.append(dict(exit=exit_rule, signal=sig, event_id=eid,
                                 half="test" if x.season.iloc[0] == 2026 else "fit", R=R,
                                 buys=int((L.action == "buy").sum()), sells=int((L.action == "sell").sum()),
                                 staked=float(-L[L.action == "buy"].cash.sum()), fees=float(L.fee.sum()),
                                 redeemed=float(L[L.action == "redeem"].n.sum())))
            print(exit_rule, sig, "done", flush=True)
    t = pd.DataFrame(rows)
    t["G"] = np.log1p(t.R)
    t.to_parquet(P / out_name("h3_backtest", bankroll, sens, xs), index=False)
    rng = np.random.default_rng(0)
    print(f"\nbankroll ${bankroll:,.0f} per event" + (f"; sensitivity {sens}" if sens else "")
          + ("; suspect rounds excluded" if xs else ""))
    for (ex, half, sig), g in t.groupby(["exit", "half", "signal"]):
        bs = [rng.choice(g.G.to_numpy(), len(g)).mean() for _ in range(5000)]
        print(f"{ex:8s} {half:4s} {sig:12s} n={len(g):2d} G={g.G.mean():+.4f} CI=[{np.percentile(bs, 2.5):+.4f}, "
              f"{np.percentile(bs, 97.5):+.4f}] w/o best={g.G.drop(g.G.idxmax()).mean():+.4f} "
              f"buys={g.buys.mean():5.1f} sells={g.sells.mean():4.1f} staked=${g.staked.mean():6.0f} fees=${g.fees.mean():5.1f}")


if __name__ == "__main__":
    main(*parse_args(sys.argv[1:]))

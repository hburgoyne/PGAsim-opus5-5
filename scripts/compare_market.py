"""Compare a simulator version with Kalshi winner prices on identical hourly snapshots.

Protocol (fixed): blend = market^(1-w) x sim^w renormalised, w fitted on 2025 events only, then
2026 scored once. The market-only placebo is the power-de-vigged market sharpened as p^k with k
fitted on 2025. CIs are bootstrap over events.

usage: python -m scripts.compare_market <sim tag>      (e.g. v1, v2)
2026 is also scored without the snapshot hours inside T1 suspect rounds (exclusion sensitivity,
`pgasim.data.timing.suspect_mask`).
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.models.baselines import winner_log_loss

P = REPO / "data" / "processed"


def _boot(diff: pd.Series, n: int = 5000) -> tuple[float, float]:
    rng = np.random.default_rng(0)
    v = diff.to_numpy()
    bs = [rng.choice(v, len(v)).mean() for _ in range(n)]
    return float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def main(tag: str) -> None:
    f = next(f for f in (tagged(P / f"sim_{tag}_probs_2016_2026.parquet"),
                         tagged(P / f"sim_{tag}_probs_2025_2026.parquet")) if f.exists())
    sim = pd.read_parquet(f)
    mk = pd.read_parquet(tagged(P / "market_panel_1h.parquet"))[
        ["event_ticker", "event_id", "time", "player_id", "mkt"]]
    ok = pd.read_parquet(tagged(P / "audit_market_vs_b0.parquet"))
    mk = mk[mk.event_ticker.isin(ok[ok.winner_quoted > 0.9].event_ticker)]
    d = sim.merge(mk, on=["event_id", "time", "player_id"]).reset_index(drop=True)
    d["mseason"] = 2000 + d.event_ticker.str.extract(r"(\d{2})$")[0].astype(int)
    tr, te = d[d.mseason == 2025], d[d.mseason == 2026]

    def blend(x, w):
        return np.where(x.mkt > 0, np.exp((1 - w) * np.log(np.maximum(x.mkt, 1e-9)) +
                                          w * np.log(np.maximum(x.sim, 1e-9))), 0.0)

    def sharp(x, k):
        return np.where(x.mkt > 0, np.maximum(x.mkt, 1e-12) ** k, 0.0)

    w = minimize_scalar(lambda w: winner_log_loss(tr, blend(tr, w)).mean(), bounds=(0, 1),
                        method="bounded").x
    k = minimize_scalar(lambda k: winner_log_loss(tr, sharp(tr, k)).mean(), bounds=(0.7, 1.6),
                        method="bounded").x
    print(f"sim {tag}: blend weight w = {w:.3f}, sharpening k = {k:.3f} (both fitted on 2025)")
    from pgasim.data.timing import suspect_mask, suspect_table
    te_x = te[~suspect_mask(te.event_id, te.time, suspect_table())]
    for season, x in [(2025, tr), (2026, te), ("2026, suspect rounds excluded", te_x)]:
        r = {"b0": winner_log_loss(x, x.b0.to_numpy()), "sim": winner_log_loss(x, x.sim.to_numpy()),
             "market": winner_log_loss(x, x.mkt.to_numpy()), "sharpened": winner_log_loss(x, sharp(x, k)),
             "blend": winner_log_loss(x, blend(x, w))}
        line = " ".join(f"{m}={v.mean():.3f}" for m, v in r.items())
        print(f"{season}: events={len(r['b0'])} {line}")
        if season != 2025:
            for ref in ("market", "sharpened"):
                diff = r[ref] - r["blend"]
                lo, hi = _boot(diff)
                print(f"   blend gain vs {ref}: {diff.mean():+.4f} (95% CI {lo:+.4f} .. {hi:+.4f}), "
                      f"better in {(diff > 0).mean():.0%} of events")
            diff = r["market"] - r["sim"]
            lo, hi = _boot(diff)
            print(f"   sim alone vs market: {diff.mean():+.4f} (95% CI {lo:+.4f} .. {hi:+.4f})")


if __name__ == "__main__":
    main(sys.argv[1])

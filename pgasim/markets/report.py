"""Summaries of a sequence of settled books (season replay, scripts/build_season.py).

season_summary(rows) reports what one compounded multiple hides (KNOWN_ISSUES, concentration):
the multiple from summed ln(1 + R), the fit and test halves separately, the multiple without the
best 1 / 3 / 10 rounds, the share of log growth from the best 10 rounds (None when the total
is not positive), G = mean ln(1 + R) per
round with a bootstrap 95 % CI that resamples EVENTS (an event's rounds stay together), the CI of
the multiple from the same draws, and the P&L split between YES and NO contracts.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

N_BOOT = 5000
SEED = 0
DROP = (1, 3, 10)


def _mult(lg) -> float:
    return float(np.exp(np.sum(lg)))


def season_summary(rows, r_col: str = "R_acc", n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """rows: one per settled round book with columns event, half ('fit' / 'test'), r_col
    (return of the book on the bankroll it was sized from), optional yes_pnl / no_pnl / pnl.
    Returns plain floats / ints (JSON-ready)."""
    r = pd.DataFrame(rows)
    out = dict(r_col=r_col, rounds=int(len(r)), events=int(r.event.nunique()) if len(r) else 0)
    if r.empty:
        return out
    lg = np.log1p(r[r_col].astype(float).to_numpy())
    r = r.assign(lg=lg)
    out["multiple"] = _mult(lg)
    for h in ("fit", "test"):
        x = r[r.half == h]
        out[f"{h}_rounds"] = int(len(x))
        out[f"{h}_multiple"] = _mult(x.lg) if len(x) else None   # undefined without rounds
        out[f"{h}_G"] = float(x.lg.mean()) if len(x) else None
    s = np.sort(lg)[::-1]
    # undefined (None) unless some round is left after dropping the best k
    out["drop_best"] = {str(k): (_mult(s[k:]) if len(s) > k else None) for k in DROP}
    tot = float(lg.sum())
    out["top10_share"] = float(s[:10].sum() / tot) if tot > 0 else None   # undefined without growth
    out["G"] = float(lg.mean())
    # bootstrap over events: resample events with replacement, keep each event's rounds together
    g = r.groupby("event").lg.agg(["sum", "size"])
    sums, sizes = g["sum"].to_numpy(), g["size"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(g), size=(n_boot, len(g)))
    bs_sum, bs_n = sums[idx].sum(axis=1), sizes[idx].sum(axis=1)
    out["G_ci"] = [float(np.percentile(bs_sum / bs_n, 2.5)), float(np.percentile(bs_sum / bs_n, 97.5))]
    out["multiple_ci"] = [float(np.exp(np.percentile(bs_sum, 2.5))), float(np.exp(np.percentile(bs_sum, 97.5)))]
    out["n_boot"], out["seed"] = int(n_boot), int(seed)
    for c in ("yes_pnl", "no_pnl", "pnl"):
        if c in r:
            out[c] = float(r[c].astype(float).sum())
    return out

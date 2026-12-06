"""Bankroll Monte Carlo for a season of the H2 round-leader strategy.

Each round's return is bootstrapped from the backtest's per-event-round returns (which already
include 0.25 Kelly sizing, the 50 % deployment cap, fees and fill limits). The bankroll compounds
only when a round has settled: round k+1 is sized off the bankroll after round k pays out.
Returns come from the $1,000 backtest below $3,000 of bankroll and from the $10,000 backtest
above; above $10,000 the dollar P&L is held at the $10,000 level (capacity beyond that is
untested).

usage: python -m scripts.season_montecarlo
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.data.snapshots import tagged
from pgasim.http import REPO

P = REPO / "data" / "processed"
ROUNDS = 120          # ~42 tournaments x R1-R3 leader markets (2026: 42 / 39 / 39)
N = 20000
START = 1000.0


def returns(bankroll: int, sig: str, half: str | None) -> np.ndarray:
    t = pd.read_parquet(tagged(P / f"h2_backtest_{bankroll}.parquet"))
    t = t[t.signal == sig]
    if half:
        t = t[t.half == half]
    return t.R.to_numpy()


def season(r_small: np.ndarray, r_big: np.ndarray, rng) -> tuple[np.ndarray, np.ndarray]:
    B = np.full(N, START)
    peak, mdd = B.copy(), np.zeros(N)
    for _ in range(ROUNDS):
        rs = rng.choice(r_small, N)
        rb = rng.choice(r_big, N)
        R = np.where(B < 3000, rs, rb)
        pnl = np.where(B <= 10000, B * R, 10000 * R)      # capacity cap above $10k
        B = np.maximum(B + pnl, 0)
        peak = np.maximum(peak, B)
        mdd = np.maximum(mdd, 1 - B / peak)
    return B, mdd


def season_uncertain(r_small: np.ndarray, r_big: np.ndarray, rng) -> tuple[np.ndarray, np.ndarray]:
    """As season(), but each simulated season first redraws the 45 test rounds with replacement,
    so the edge itself is uncertain (its spread matches the backtest's confidence interval)."""
    n = len(r_small)
    idx = rng.integers(0, n, (N, n))                    # one bootstrap sample of rounds per season
    B = np.full(N, START)
    peak, mdd = B.copy(), np.zeros(N)
    rows = np.arange(N)
    for _ in range(ROUNDS):
        k = idx[rows, rng.integers(0, n, N)]
        R = np.where(B < 3000, r_small[k], r_big[k])
        pnl = np.where(B <= 10000, B * R, 10000 * R)
        B = np.maximum(B + pnl, 0)
        peak = np.maximum(peak, B)
        mdd = np.maximum(mdd, 1 - B / peak)
    return B, mdd


def main() -> None:
    rng = np.random.default_rng(1)
    t1, t10 = returns(1000, "blend", "test"), returns(10000, "blend", "test")
    a1, a10 = returns(1000, "blend", None), returns(10000, "blend", None)
    m1, m10 = returns(1000, "market", "test"), returns(10000, "market", "test")
    scen = {
        "A  out-of-sample (test half)": (t1, t10),
        "B  all 2026 (half in-sample, optimistic)": (a1, a10),
        "C  half the out-of-sample edge": (t1 - t1.mean() / 2, t10 - t10.mean() / 2),
        "D  no edge (same risk, placebo mean)": (t1 - t1.mean() + m1.mean(), t10 - t10.mean() + m10.mean()),
    }
    print(f"start ${START:,.0f}, {ROUNDS} round-leader rounds, {N:,} simulated seasons\n")
    rows = []
    t1_, t10_ = returns(1000, "blend", "test"), returns(10000, "blend", "test")
    for name, (rs, rb) in list(scen.items()) + [("E  out-of-sample, edge uncertain (central case)", (None, None))]:
        if rs is None:
            # pair the two bankroll levels by event-round so a redraw picks the same round
            t = pd.read_parquet(tagged(P / "h2_backtest_1000.parquet"))
            u = pd.read_parquet(tagged(P / "h2_backtest_10000.parquet"))
            k = ["event_id", "target"]
            j = t[(t.signal == "blend") & (t.half == "test")][k + ["R"]].merge(
                u[(u.signal == "blend") & (u.half == "test")][k + ["R"]], on=k, suffixes=("_1", "_10"))
            rs, rb = j.R_1.to_numpy(), j.R_10.to_numpy()
            B, mdd = season_uncertain(rs, rb, rng)
        else:
            B, mdd = season(rs, rb, rng)
        q = np.percentile(B, [5, 25, 50, 75, 95])
        rows.append(dict(scenario=name, mean_R=f"{rs.mean():+.2%}", p5=q[0], p25=q[1], median=q[2],
                         p75=q[3], p95=q[4], p_loss=(B < START).mean(), p_half=(B < START / 2).mean(),
                         median_dd=np.median(mdd)))
    df = pd.DataFrame(rows)
    for c in ("p5", "p25", "median", "p75", "p95"):
        df[c] = df[c].map(lambda v: f"${v:,.0f}")
    for c in ("p_loss", "p_half", "median_dd"):
        df[c] = df[c].map(lambda v: f"{v:.0%}")
    print(df.to_string(index=False))


if __name__ == "__main__":
    main()

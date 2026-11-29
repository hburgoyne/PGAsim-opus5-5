"""Two checks on the estimated hole completion times (KNOWN_ISSUES #5): is the round-leader edge a
real speed edge or look-ahead from estimates that run ahead of play? Exploratory diagnostics, not
tests of a trading rule; nothing here is fitted on P&L.

usage:
  python -m scripts.check_hole_timing shift [minutes ...]   (default 15 30 45 60)
      Delays every estimated hole time by each amount, rebuilds the 2026 snapshots, re-runs
      eval_round_leader / compare_round_leader / the H2 backtest ($1,000) on them and prints the
      blend's log-loss gain over the sharpened market and the blend's G, per half. If the edge
      were look-ahead from early estimates, a delay of the size of the estimation error should
      remove it; a speed edge should shrink only gradually.
      Outputs in data/tmp/timing/ (git-ignored). About 10 min per delay; delays run in parallel.
  python -m scripts.check_hole_timing reaction
      For every eagle-or-better and double-bogey-or-worse of a player whose Kalshi winner (2025-26)
      or round-leader (2026) market is between 3c and 97c, the signed change in the market's
      logit in each hour around the hole's *estimated* completion time (hour 0 = the hourly candle
      whose period contains the estimate). Accurate estimates and a fast market put the reaction
      in hour 0; estimates that run early push it into hour +1; late estimates into hour -1.
      Split by where in its hour the estimate falls and by hole order (errors grow through a
      round; market latency should not).
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from pgasim.http import REPO

P = REPO / "data" / "processed"
OUT = REPO / "data" / "tmp" / "timing"
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")


# ------------------------------------------------------------------ check 1: shifted hole times
def _run_shift(m: float) -> str:
    import contextlib
    import io
    from scripts import backtest_round_leader, build_snapshots, compare_round_leader, eval_round_leader
    OUT.mkdir(parents=True, exist_ok=True)
    tag = f"shift{int(m)}"
    snaps, rl, panel, bt = (OUT / f"{x}_{tag}.parquet" for x in ("snapshots", "rl", "panel", "h2"))
    with contextlib.redirect_stdout(io.StringIO()):
        if not snaps.exists():
            build_snapshots.main(shift_min=m, seasons=(2026, 2026), out=snaps)
        eval_round_leader.main(2026, 2026, True, snaps_path=snaps, out_path=rl, shift_min=m)
        compare_round_leader.main(rl_path=rl, out=panel)
        backtest_round_leader.main(1000.0, panel=panel, out=bt)
    return tag


def _summary(panel_path, bt_path, label: str) -> None:
    from scipy.optimize import minimize_scalar
    from scripts.compare_round_leader import ce
    d = pd.read_parquet(panel_path)
    tr, te = d[d.start < SPLIT], d[d.start >= SPLIT]

    def blend(z, w):
        return np.exp((1 - w) * np.log(np.maximum(z.mkt, 1e-9)) + w * np.log(np.maximum(z.p, 1e-9))) * (z.mkt > 0)
    w = minimize_scalar(lambda w: ce(tr.assign(b=blend(tr, w)), "b").mean(), bounds=(0, 1), method="bounded").x
    k = minimize_scalar(lambda k: ce(tr.assign(b=np.maximum(tr.mkt, 1e-12) ** k * (tr.mkt > 0)), "b").mean(),
                        bounds=(0.5, 2.0), method="bounded").x
    rng = np.random.default_rng(0)
    out = [f"{label:>9s}  w={w:.3f}"]
    for name, z in (("fit", tr), ("test", te)):
        z = z.assign(b=blend(z, w), sh=np.maximum(z.mkt, 1e-12) ** k * (z.mkt > 0))
        g = (ce(z, "sh") - ce(z, "b")).dropna()
        bs = [rng.choice(g.to_numpy(), len(g)).mean() for _ in range(5000)]
        out.append(f"{name} gain {g.mean():+.3f} [{np.percentile(bs, 2.5):+.3f}, {np.percentile(bs, 97.5):+.3f}]")
    t = pd.read_parquet(bt_path)
    for name in ("fit", "test"):
        g = t[(t.signal == "blend") & (t.half == name)].G
        bs = [rng.choice(g.to_numpy(), len(g)).mean() for _ in range(5000)]
        out.append(f"{name} G {g.mean() * 100:+.2f}% [{np.percentile(bs, 2.5) * 100:+.2f}, {np.percentile(bs, 97.5) * 100:+.2f}]")
    print("  ".join(out), flush=True)


def shift(minutes: list[float]) -> None:
    with ProcessPoolExecutor(max_workers=len(minutes)) as ex:
        list(ex.map(_run_shift, minutes))
    print("Blend vs sharpened market (dead-heat log loss, nats; + = blend better) and blend G per "
          "event-round ($1,000), 95 % event-round bootstrap CIs. w, k refitted on the fit half.\n")
    _summary(P / "round_leader_vs_market_2026.parquet", P / "h2_backtest_1000.parquet", "+0 min")
    for m in minutes:
        _summary(OUT / f"panel_shift{int(m)}.parquet", OUT / f"h2_shift{int(m)}.parquet", f"+{int(m)} min")


# ------------------------------------------------------------------ check 3: market reaction
def _logit(p):
    p = np.clip(p, 0.005, 0.995)
    return np.log(p / (1 - p))


def _big_holes(event_ids) -> pd.DataFrame:
    from pgasim.data.snapshots import hole_times
    rounds = pd.read_parquet(P / "rounds.parquet")
    holes = pd.read_parquet(P / "holes.parquet")
    rounds, holes = rounds[rounds.event_id.isin(event_ids)], holes[holes.event_id.isin(event_ids)]
    parts = [hole_times(rounds[rounds.event_id == e], holes[holes.event_id == e]) for e in event_ids]
    h = pd.concat(parts, ignore_index=True).dropna(subset=["par", "strokes", "done_time"])
    h["rel"] = h.strokes - h.par
    big = h[(h.rel <= -2) | (h.rel >= 2)].copy()
    big["sign"] = np.where(big.rel < 0, 1.0, -1.0)            # expected direction of the price
    # drop a big hole if the same player has another one within 3 h (overlapping reactions)
    big = big.sort_values(["event_id", "player_id", "done_time"])
    gap_prev = big.groupby(["event_id", "player_id"]).done_time.diff()
    gap_next = -big.groupby(["event_id", "player_id"]).done_time.diff(-1)
    lim = pd.Timedelta(hours=3)
    return big[~((gap_prev < lim) | (gap_next < lim))]


LAGS = range(-2, 4)


def _responses(big: pd.DataFrame, mids: pd.DataFrame, keys: list[str], market: str) -> pd.DataFrame:
    """mids: keys + player_id + time (on the hour) + mid. One row per big hole with the signed
    logit change in each hour k (hour 0 = candle containing the estimate)."""
    m = mids[mids.time.dt.minute.eq(0) & mids.mid.notna()]
    series = {k: g.set_index("time").mid.sort_index() for k, g in m.groupby(keys + ["player_id"])}
    rows = []
    for r in big.itertuples(index=False):
        key = tuple(getattr(r, k) for k in keys) + (r.player_id,)
        s = series.get(key)
        if s is None:
            continue
        tau = r.done_time
        h0 = tau.ceil("h")
        need = [h0 + pd.Timedelta(hours=k) for k in range(LAGS.start - 1, LAGS.stop)]
        if not all(t in s.index for t in need):
            continue
        L = _logit(s.loc[need].to_numpy())
        pre = s.loc[h0 - pd.Timedelta(hours=1)]
        if not 0.03 <= pre <= 0.97:
            continue
        d = r.sign * np.diff(L)
        rows.append(dict(market=market, event_id=r.event_id, order=int(r.order), rel=int(r.rel),
                         frac=(tau - (h0 - pd.Timedelta(hours=1))) / pd.Timedelta(hours=1),
                         **{f"k{k}": v for k, v in zip(LAGS, d)}))
    return pd.DataFrame(rows)


def _table(d: pd.DataFrame, label: str, rng) -> None:
    cols = [f"k{k}" for k in LAGS]
    ev = d.event_id.unique()
    by = {e: g[cols].to_numpy() for e, g in d.groupby("event_id")}
    bs = []
    for _ in range(2000):
        x = np.vstack([by[e] for e in rng.choice(ev, len(ev))])
        bs.append(x.mean(0))
    bs = np.array(bs)
    mean = d[cols].mean().to_numpy()
    tot = mean[1:].sum()                                       # hours -1 .. +3
    late = mean[3:].sum() / tot if tot > 0 else np.nan          # share in hours +1 .. +3
    bl = bs[:, 3:].sum(1) / bs[:, 1:].sum(1)
    cells = "  ".join(f"{k:+d}: {m:+.3f} [{lo:+.3f},{hi:+.3f}]" for k, m, lo, hi in
                      zip(LAGS, mean, np.percentile(bs, 2.5, 0), np.percentile(bs, 97.5, 0)))
    print(f"{label:34s} n={len(d):4d} ev={len(ev):3d}  {cells}  share after hour 0: {late:.0%} "
          f"[{np.nanpercentile(bl, 2.5):.0%}, {np.nanpercentile(bl, 97.5):.0%}]")


def reaction() -> None:
    win = pd.read_parquet(P / "market_panel_1h.parquet", columns=["event_id", "time", "player_id", "mid"])
    rl = pd.read_parquet(P / "round_leader_vs_market_2026.parquet",
                         columns=["event_id", "target", "time", "player_id", "mid"])
    big = _big_holes(sorted(set(win.event_id) | set(rl.event_id)))
    d_w = _responses(big, win, ["event_id"], "winner")
    big_r = big.rename(columns={"round": "target"})
    d_r = _responses(big_r, rl, ["event_id", "target"], "round leader")
    d = pd.concat([d_w, d_r], ignore_index=True)
    OUT.mkdir(parents=True, exist_ok=True)
    d.to_parquet(OUT / "reaction.parquet", index=False)
    rng = np.random.default_rng(0)
    print("Signed change in market logit (+ = in the direction the score implies) in each hour k "
          "around the estimated hole time; hour 0 = the candle containing the estimate. Mean "
          "[95 % event bootstrap CI].\n")
    for mk, g in d.groupby("market"):
        _table(g, f"{mk}: all", rng)
        for lo, hi, nm in ((0, 1 / 3, "estimate in 1st third of hour"), (1 / 3, 2 / 3, "2nd third"),
                           (2 / 3, 1.01, "3rd third")):
            _table(g[(g.frac > lo) & (g.frac <= hi)], f"{mk}: {nm}", rng)
        for lo, hi, nm in ((1, 6, "holes 1-6 of the round"), (7, 12, "holes 7-12"), (13, 18, "holes 13-18")):
            _table(g[g.order.between(lo, hi)], f"{mk}: {nm}", rng)
        print()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "reaction"
    if cmd == "shift":
        shift([float(x) for x in sys.argv[2:]] or [15.0, 30.0, 45.0, 60.0])
    else:
        reaction()

"""Hole simulator vs Kalshi round-leader markets (R1 / R2 / R3) on identical hourly snapshots.

Score per (event, round): mean over snapshots of the dead-heat cross-entropy
-sum_i y_i log p_i (y = 1/N for each of N tied leaders), p floored at 1e-4 and renormalised.
Market = power de-vig of hourly mids. Blend = market^(1-w) x sim^w, w fitted on events before
2026-07-01 and scored on the rest (a split fixed before looking at results).

usage: python -m scripts.compare_round_leader
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar

from pgasim.http import REPO
from pgasim.markets.audit import book_code, match_events, power_devig, quote_grid
from scripts.audit_markets import _key

P = REPO / "data" / "processed"
KIND = {1: "r1_lead", 2: "r2_lead", 3: "r3_lead"}
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")


def ce(df: pd.DataFrame, col: str) -> pd.Series:
    q = np.where(df.alive, np.maximum(df[col].fillna(0), 1e-4), 0.0)
    q = q / pd.Series(q).groupby([df.event_id.values, df.target.values, df.time.values]).transform("sum").values
    l = -df.y.to_numpy() * np.log(np.where(q > 0, q, 1.0))
    per = pd.Series(l).groupby([df.event_id.values, df.target.values, df.time.values]).sum()
    return per.groupby(level=[0, 1]).mean()


def main(rl_path=None, out=None) -> None:
    rl = pd.read_parquet(rl_path or P / "round_leader_2026_2026_hourly.parquet")
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    kev = pd.read_parquet(P / "kalshi_events.parquet")
    ev = pd.read_parquet(P / "events.parquet")
    res = pd.read_parquet(P / "results.parquet")[["event_id", "player_id", "name"]]
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet")
    names = res.assign(key=_key(res.name))
    # map tournaments through the winner market (date + name matching is reliable there, since
    # winner markets settle on the last day); round markets share its tournament code
    wm = match_events(kev[kev.kind == "winner"], kmk[kmk.kind == "winner"], ev)
    code2espn = dict(zip(wm.event_ticker.map(book_code), wm.espn_id))
    rows = []
    for target, kind in KIND.items():
        m = kev[kev.kind == kind][["event_ticker"]].copy()
        m["espn_id"] = m.event_ticker.map(book_code).map(code2espn)
        m = m.dropna(subset=["espn_id"])
        for _, r in m.iterrows():
            x = rl[(rl.event_id == r.espn_id) & (rl.target == target)]
            if x.empty:
                continue
            bid, ask = quote_grid(c, r.event_ticker)
            if bid.empty:
                continue
            mid = (bid + ask) / 2
            tk = kmk[kmk.event_ticker == r.event_ticker][["ticker", "yes_sub_title"]]
            tk = tk.assign(key=_key(tk.yes_sub_title)).merge(names[names.event_id == r.espn_id], on="key")
            tk = tk.drop_duplicates("ticker").drop_duplicates("player_id", keep=False)
            mid = mid[[t for t in tk.ticker if t in mid.columns]]
            mid.columns = tk.set_index("ticker").loc[mid.columns, "player_id"].to_numpy()
            times = pd.DatetimeIndex(sorted(x.time.unique()))
            times = times[(times >= mid.index.min()) & (times <= mid.index.max())]
            if len(times) < 3:
                continue
            g = mid.reindex(mid.index.union(times)).ffill().loc[times]
            long = g.stack().rename("mid").reset_index()
            long.columns = ["time", "player_id", "mid"]
            y = x[x.time.isin(times)].merge(long, on=["time", "player_id"], how="left")
            y["mkt"] = 0.0
            for t, gg in y.groupby("time"):
                ok = gg.alive & gg.mid.notna()
                if ok.sum() >= 5:
                    y.loc[gg.index[ok], "mkt"] = power_devig(gg.mid[ok].to_numpy())
            # snapshots with fewer than 5 usable quotes have no market (mkt = 0 for everyone):
            # drop them rather than score a uniform floor
            y = y[y.groupby("time").mkt.transform("max") > 0]
            if y.empty or y[y.y > 0].mid.notna().mean() < 0.9:      # leader's market not matched
                continue
            y["ticker"] = y.player_id.map(dict(zip(tk.player_id, tk.ticker)))
            y["event_ticker"] = r.event_ticker
            y["start"] = ev.set_index("event_id").start.get(r.espn_id)
            rows.append(y)
    d = pd.concat(rows, ignore_index=True)
    d.to_parquet(out or P / "round_leader_vs_market_2026.parquet", index=False)
    tr, te = d[d.start < SPLIT], d[d.start >= SPLIT]

    def blend(z, w):
        return np.exp((1 - w) * np.log(np.maximum(z.mkt, 1e-9)) + w * np.log(np.maximum(z.p, 1e-9))) * (z.mkt > 0)
    w = minimize_scalar(lambda w: ce(tr.assign(b=blend(tr, w)), "b").mean(), bounds=(0, 1),
                        method="bounded").x
    k = minimize_scalar(lambda k: ce(tr.assign(b=np.maximum(tr.mkt, 1e-12) ** k * (tr.mkt > 0)), "b").mean(),
                        bounds=(0.5, 2.0), method="bounded").x
    print(f"blend weight on the simulator, fitted on events before {SPLIT.date()}: {w:.3f}; "
          f"market sharpening exponent k = {k:.3f}")
    for name, z in (("fit (Jan-Jun 2026)", tr), ("test (Jul-Nov 2026)", te)):
        z = z.assign(b=blend(z, w), sh=np.maximum(z.mkt, 1e-12) ** k * (z.mkt > 0))
        a, s_, b, sh = ce(z, "mkt"), ce(z, "p"), ce(z, "b"), ce(z, "sh")
        print(f"{name}: event-rounds={len(a)}")
        for t in (1, 2, 3):
            sel = a.index.get_level_values(1) == t
            print(f"   R{t} leader: n={sel.sum():2d} market={a[sel].mean():.3f} sim={s_[sel].mean():.3f} "
                  f"blend={b[sel].mean():.3f}")
        diff = a - b
        rng = np.random.default_rng(0)
        bs = [rng.choice(diff.to_numpy(), len(diff)).mean() for _ in range(5000)]
        print(f"   all: market={a.mean():.3f} sharpened={sh.mean():.3f} sim={s_.mean():.3f} "
              f"blend={b.mean():.3f}; blend gain vs market {diff.mean():+.4f} "
              f"(95% CI {np.percentile(bs, 2.5):+.4f} .. {np.percentile(bs, 97.5):+.4f})")
        d2 = sh - b
        bs2 = [rng.choice(d2.to_numpy(), len(d2)).mean() for _ in range(5000)]
        print(f"   blend gain vs sharpened market {d2.mean():+.4f} (95% CI "
              f"{np.percentile(bs2, 2.5):+.4f} .. {np.percentile(bs2, 97.5):+.4f}), better in "
              f"{(d2 > 0).mean():.0%} of event-rounds")
        # exploratory: the simulator one hour stale (latest snapshot at or before t - 1 h; before
        # the round the stale and fresh simulator are the same). If the gain needs fresh hole
        # data, it may come from estimated hole times running ahead of reality (KNOWN_ISSUES #5).
        pv = z[["event_id", "target", "player_id", "time", "p"]].rename(columns={"p": "p_stale"})
        pv["time"] = pv.time + pd.Timedelta(hours=1)
        zs = pd.merge_asof(z.sort_values("time"), pv.sort_values("time"), on="time",
                           by=["event_id", "target", "player_id"], direction="backward")
        zs["p_stale"] = zs.p_stale.where(~zs.pre_round.astype(bool), zs.p)
        ok = zs.p_stale.notna().groupby([zs.event_id, zs.target, zs.time]).transform("all")
        zs = zs[ok].assign(p=lambda q: q.p_stale)
        zs = zs.assign(b=blend(zs, w), sh=np.maximum(zs.mkt, 1e-12) ** k * (zs.mkt > 0))
        d4 = (ce(zs, "sh") - ce(zs, "b")).dropna()
        bs4 = [rng.choice(d4.to_numpy(), len(d4)).mean() for _ in range(5000)]
        print(f"   [exploratory] simulator 1 h stale: blend gain vs sharpened {d4.mean():+.4f} "
              f"(95% CI {np.percentile(bs4, 2.5):+.4f} .. {np.percentile(bs4, 97.5):+.4f})")
        if "round_done" in z:
            # exploratory: without snapshots where the estimated state says the round is over
            zz = z[~z.round_done.astype(bool)]
            a2, b2, sh2 = ce(zz, "mkt"), ce(zz, "b"), ce(zz, "sh")
            d3 = (sh2 - b2).dropna()
            bs3 = [rng.choice(d3.to_numpy(), len(d3)).mean() for _ in range(5000)]
            print(f"   [exploratory] excluding finished-round snapshots ({z.round_done.mean():.1%} of rows): "
                  f"market={a2.mean():.3f} blend={b2.mean():.3f}; blend gain vs sharpened {d3.mean():+.4f} "
                  f"(95% CI {np.percentile(bs3, 2.5):+.4f} .. {np.percentile(bs3, 97.5):+.4f})")


if __name__ == "__main__":
    main()

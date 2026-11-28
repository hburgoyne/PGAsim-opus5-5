"""Phase-0 audit of Kalshi PGA Tour markets. Prints markdown tables (redirect to a file).

Uses the processed tables from pgasim.data.build and pgasim.markets.build, and hourly candles of the
winner markets. All prices are the candle *close* of the yes bid / yes ask in that hour.

usage: python -m scripts.audit_markets > data/tmp/audit.md
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.markets.audit import P, linear_devig, match_events, phase_of, power_devig, round_windows

BANDS = [0, 0.01, 0.03, 0.10, 0.30, 1.01]
BAND_LABELS = ["<1c", "1-3c", "3-10c", "10-30c", ">=30c"]


def md(df: pd.DataFrame, floatfmt: str = "{:,.3g}") -> str:
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_float_dtype(df[c]):
            df[c] = df[c].map(lambda v: "" if pd.isna(v) else floatfmt.format(v))
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(v) for v in r.values) + " |")
    return "\n".join(lines)


def load():
    ev = pd.read_parquet(P / "events.parquet")
    rounds = pd.read_parquet(P / "rounds.parquet")
    res = pd.read_parquet(P / "results.parquet")
    kev = pd.read_parquet(P / "kalshi_events.parquet")
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet")
    return ev, rounds, res, kev, kmk, c


def main() -> None:
    ev, rounds, res, kev, kmk, c = load()

    # ---------------------------------------------------------------- coverage by market type
    print("## 1. Coverage by market type\n")
    cov = kmk.groupby("kind").agg(series=("series", "nunique"), events=("event_ticker", "nunique"),
                                  markets=("ticker", "size"),
                                  contracts_M=("volume", lambda x: x.sum() / 1e6),
                                  first_open=("open_time", "min"))
    cov["first_open"] = cov.first_open.dt.strftime("%Y-%m-%d")
    print(md(cov.sort_values("contracts_M", ascending=False).reset_index()))
    print()

    # ---------------------------------------------------------------- winner markets
    win = kmk[kmk.kind == "winner"]
    wev = kev[kev.kind == "winner"]
    m = match_events(wev, win, ev)
    c = c[c.event_ticker.isin(m.event_ticker)].copy()
    c["mid"] = np.where((c.bid_close > 0) | (c.ask_close < 1), (c.bid_close + c.ask_close) / 2,
                        np.nan)
    c["spread"] = c.ask_close - c.bid_close
    c["px"] = c.price_mean.fillna(c.price_close).fillna(c.price_previous).fillna(c.mid)
    c["dollars"] = c.volume * c.px
    # phase of every candle
    parts = []
    for _, r in m.iterrows():
        w = round_windows(rounds, r.espn_id)
        x = c[c.event_ticker == r.event_ticker].copy()
        if w.empty or x.empty:
            continue
        x["phase"] = phase_of(x.time, w)
        x["espn_id"] = r.espn_id
        parts.append(x)
    c = pd.concat(parts)

    print("## 2. Winner markets per event\n")
    per = c.groupby("event_ticker").agg(contracts_M=("volume", lambda v: v.sum() / 1e6),
                                        dollars_k=("dollars", lambda v: v.sum() / 1e3))
    per = per.join(m.set_index("event_ticker")[["espn_name"]])
    per = per.join(win.groupby("event_ticker").ticker.size().rename("markets"))
    per["season"] = per.index.str[-2:].map(lambda s: 2000 + int(s))
    print("Dollar volume is the sum over hourly candles of contracts x mean trade price.\n")
    by_season = per.groupby("season").agg(events=("markets", "size"),
                                          median_contracts_M=("contracts_M", "median"),
                                          median_dollars_k=("dollars_k", "median"),
                                          total_dollars_k=("dollars_k", "sum"))
    print(md(by_season.reset_index()))
    print()
    print(md(per.sort_values("dollars_k", ascending=False).head(15).reset_index()
             [["event_ticker", "espn_name", "markets", "contracts_M", "dollars_k"]]))
    print()

    print("## 3. Where the volume trades (winner markets)\n")
    c["band"] = pd.cut(c.px, BANDS, labels=BAND_LABELS, right=False)
    vb = c.groupby("band", observed=False).agg(contracts_M=("volume", lambda v: v.sum() / 1e6),
                                               dollars_k=("dollars", lambda v: v.sum() / 1e3))
    vb["share_of_dollars"] = vb.dollars_k / vb.dollars_k.sum()
    print(md(vb.reset_index()))
    print()
    vp = c.groupby("phase").agg(dollars_k=("dollars", lambda v: v.sum() / 1e3))
    vp["share"] = vp.dollars_k / vp.dollars_k.sum()
    print(md(vp.reset_index()))
    print()

    # ---------------------------------------------------------------- overround and spreads
    print("## 4. Overround and spreads (winner markets, 2026 season events)\n")
    c26 = c[c.event_ticker.str.endswith("26")]
    snap = c26.groupby(["event_ticker", "time", "phase"]).agg(
        sum_ask=("ask_close", lambda a: a[a < 1].sum()), sum_bid=("bid_close", "sum"),
        sum_mid=("mid", "sum"), quoted=("mid", "count")).reset_index()
    ov = snap.groupby("phase")[["sum_bid", "sum_mid", "sum_ask", "quoted"]].median()
    print("Median over event-hours of the sum across players (a fair book sums to 1).\n")
    print(md(ov.reset_index()))
    print()
    c26 = c26.assign(mband=pd.cut(c26.mid, BANDS, labels=BAND_LABELS, right=False))
    sp = c26.dropna(subset=["mid"]).groupby("mband", observed=False).agg(
        median_spread_c=("spread", lambda s: 100 * s.median()),
        mean_spread_c=("spread", lambda s: 100 * s.mean()),
        rel_spread=("spread", lambda s: np.nan), n=("spread", "size"))
    rel = c26.dropna(subset=["mid"]).assign(r=lambda d: d.spread / d.mid).groupby(
        "mband", observed=False).r.median()
    sp["rel_spread"] = rel
    print("Spread in cents by mid-price band; rel_spread = spread / mid.\n")
    print(md(sp.reset_index()))
    print()

    # ---------------------------------------------------------------- calibration / de-vig
    print("## 5. How good is the market? Winner log loss at phase snapshots\n")
    winners = res[res.position == "1"][["event_id", "player_id", "name"]]
    win_tk = win[win.result == "yes"][["event_ticker", "ticker"]]
    rows, cal = [], []
    for et, x in c.groupby("event_ticker"):
        if et not in set(win_tk.event_ticker):
            continue
        wt = win_tk[win_tk.event_ticker == et].ticker.iloc[0]
        for ph in ["pre", "R1", "R2", "R3", "R4"]:
            y = x[x.phase == ph]
            if y.empty:
                continue
            # snapshot: last hour of the phase (pre = just before the first tee time)
            t = y.time.max() if ph == "pre" else y.time.min() + (y.time.max() - y.time.min()) / 2
            s = x[x.time == x.time[x.time <= t].max()].dropna(subset=["mid"])
            if len(s) < 5 or wt not in set(s.ticker):
                continue
            p = s.mid.to_numpy()
            iw = int(np.where(s.ticker.to_numpy() == wt)[0][0])
            for name, q in [("linear", linear_devig(p)), ("power", power_devig(p))]:
                q = np.maximum(q, 1e-4)
                q = q / q.sum()
                rows.append(dict(event_ticker=et, phase=ph, method=name, ll=-np.log(q[iw]),
                                 n=len(p), sum_mid=p.sum()))
                if name == "power":
                    cal.append(pd.DataFrame(dict(phase=ph, q=q, y=(np.arange(len(q)) == iw))))
    ll = pd.DataFrame(rows)
    if ll.empty:
        print("(no snapshots)")
        return
    t5 = ll.pivot_table(index="phase", columns="method", values="ll", aggfunc="mean")
    t5["events"] = ll[ll.method == "power"].groupby("phase").size()
    t5["uniform"] = ll[ll.method == "power"].groupby("phase").n.apply(lambda n: np.log(n).mean())
    print("Mean winner log loss (lower is better); 'uniform' = every quoted player equal.\n")
    print(md(t5.reindex(["pre", "R1", "R2", "R3", "R4"]).reset_index()))
    print()
    cal = pd.concat(cal)
    cal["band"] = pd.cut(cal.q, [0, .005, .01, .02, .05, .1, .2, .5, 1.01], right=False)
    cb = cal.groupby("band", observed=False).agg(n=("y", "size"), mean_q=("q", "mean"),
                                                 win_rate=("y", "mean"), wins=("y", "sum"))
    print("Calibration of power-de-vigged prices, all phase snapshots pooled.\n")
    print(md(cb.reset_index().assign(band=lambda d: d.band.astype(str))))
    print()


if __name__ == "__main__":
    main()

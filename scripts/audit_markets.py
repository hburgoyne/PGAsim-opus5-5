"""Phase-0 audit of Kalshi PGA Tour markets. Prints markdown tables (redirect to a file).

Uses the processed tables from pgasim.data.build and pgasim.markets.build, and hourly candles of the
winner markets. All prices are the candle *close* of the yes bid / yes ask in that hour.

usage: python -m scripts.audit_markets > data/tmp/audit.md
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.markets.audit import (P, book_code, linear_devig, match_events, phase_of, power_devig,
                                  quote_grid, round_windows)

BANDS = [0, 0.01, 0.03, 0.10, 0.30, 1.01]
BAND_LABELS = ["<1c", "1-3c", "3-10c", "10-30c", ">=30c"]


def season_of(tickers: pd.Series) -> pd.Series:
    """Season from the last two-digit year in an event ticker (KXPGATOUR-THRC26 -> 2026)."""
    return 2000 + tickers.str.extract(r"(\d{2})(?!.*\d)")[0].astype(float).fillna(0).astype(int)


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
    per["season"] = season_of(per.index.to_series()).to_numpy()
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

    # ---------------------------------------------------------------- grids per event
    close = win.set_index("ticker").close_time
    winner_tk = win[win.result == "yes"].set_index("event_ticker").ticker
    hour_rows, spread_rows, snap_rows = [], [], []
    for _, r in m.iterrows():
        w = round_windows(rounds, r.espn_id)
        bid, ask = quote_grid(c, r.event_ticker)
        if w.empty or bid.empty:
            continue
        # a market's quotes stop at its close (withdrawn players settle early)
        closed = pd.DataFrame({t: bid.index > close.get(t, bid.index.max()) for t in bid.columns},
                              index=bid.index)
        bid, ask = bid.mask(closed), ask.mask(closed)
        mid = (bid + ask) / 2
        ph = phase_of(pd.Series(bid.index, index=bid.index), w)
        hr = pd.DataFrame(dict(event_ticker=r.event_ticker, phase=ph, sum_bid=bid.sum(1),
                               sum_ask=ask.sum(1), sum_mid=mid.sum(1), quoted=mid.count(1)))
        hour_rows.append(hr[hr.quoted >= 10])
        sp = (ask - bid).stack().rename("spread").to_frame().join(mid.stack().rename("mid"))
        sp["event_ticker"] = r.event_ticker
        spread_rows.append(sp)
        # causal snapshots: 1 h before the first tee time of each round, and 4 h into round 4
        starts = w.set_index("round").start
        points = {f"before R{int(k)}": t - pd.Timedelta(hours=1) for k, t in starts.items()}
        if 4 in starts:
            points["R4 +4h"] = starts[4] + pd.Timedelta(hours=4)
        wt = winner_tk.get(r.event_ticker)
        for name, t in points.items():
            if wt is None or t < mid.index.min() or t > mid.index.max():
                continue
            row = mid.loc[mid.index[mid.index <= t].max()].dropna()
            if len(row) < 10 or wt not in row.index:
                continue
            snap_rows.append(dict(event_ticker=r.event_ticker, point=name, t=t,
                                  mids=row.to_numpy(), win_idx=int(np.where(row.index == wt)[0][0])))

    hours = pd.concat(hour_rows)
    spreads = pd.concat(spread_rows)
    print("## 4. Overround and spreads (winner markets)\n")
    print("Hourly book, quotes carried forward, one-sided placeholder quotes dropped. Median over "
          "event-hours of the sum across players (a fair book sums to 1).\n")
    hours["season"] = season_of(hours.event_ticker)
    ov = hours.groupby(["season", "phase"])[["sum_bid", "sum_mid", "sum_ask", "quoted"]].median()
    print(md(ov.reset_index()))
    print()
    spreads["mband"] = pd.cut(spreads.mid, BANDS, labels=BAND_LABELS, right=False)
    spreads["season"] = season_of(spreads.event_ticker)
    spt = spreads.groupby(["season", "mband"], observed=False).agg(
        median_spread_c=("spread", lambda v: 100 * v.median()),
        mean_spread_c=("spread", lambda v: 100 * v.mean()), n=("spread", "size"))
    spt["median_rel_spread"] = spreads.assign(rel=spreads.spread / spreads.mid).groupby(
        ["season", "mband"], observed=False).rel.median()
    print("Spread in cents by mid-price band; rel = spread / mid.\n")
    print(md(spt.reset_index()))
    print()

    # ---------------------------------------------------------------- calibration / de-vig
    print("## 5. How good is the market? Winner log loss at causal snapshots\n")
    rows, cal = [], []
    for s in snap_rows:
        p = s["mids"]
        for name, q in [("linear", linear_devig(p)), ("power", power_devig(p))]:
            q = np.maximum(q, 1e-4)
            q = q / q.sum()
            rows.append(dict(event_ticker=s["event_ticker"], point=s["point"], method=name,
                             ll=-np.log(q[s["win_idx"]]), n=len(p), sum_mid=p.sum(),
                             p_winner=q[s["win_idx"]]))
            if name == "power":
                cal.append(pd.DataFrame(dict(point=s["point"], q=q,
                                             y=(np.arange(len(q)) == s["win_idx"]))))
    ll = pd.DataFrame(rows)
    if ll.empty:
        print("(no snapshots)")
        return
    order = ["before R1", "before R2", "before R3", "before R4", "R4 +4h"]
    t5 = ll.pivot_table(index="point", columns="method", values="ll", aggfunc="mean")
    pw = ll[ll.method == "power"].groupby("point")
    t5["events"] = pw.size()
    t5["uniform"] = pw.n.apply(lambda n: np.log(n).mean())
    t5["median_p_winner"] = pw.p_winner.median()
    print("Mean winner log loss (lower is better; p floored at 1e-4). 'uniform' = every quoted "
          "player equal.\n")
    print(md(t5.reindex(order).reset_index()))
    print()
    cal = pd.concat(cal)
    cal["band"] = pd.cut(cal.q, [0, .005, .01, .02, .05, .1, .2, .5, 1.01], right=False)
    cb = cal.groupby("band", observed=False).agg(n=("y", "size"), mean_q=("q", "mean"),
                                                 win_rate=("y", "mean"), wins=("y", "sum"))
    print("Calibration of power-de-vigged mids, all snapshots pooled.\n")
    print(md(cb.reset_index().assign(band=lambda d: d.band.astype(str))))
    print()
    ll.to_parquet(P / "audit_winner_snapshots.parquet", index=False)

    market_vs_b0(kmk, c, m, res)
    cross_market(kmk, pd.read_parquet(P / "kalshi_candles_60m.parquet"), m, rounds, res, ev)


def cross_market(kmk: pd.DataFrame, c: pd.DataFrame, m: pd.DataFrame, rounds: pd.DataFrame,
                 res: pd.DataFrame, ev: pd.DataFrame) -> None:
    """Top-N books vs the winner book for the same players at causal snapshots."""
    print("## 6. Cross-market consistency (winner vs top 5/10/20 vs make cut)\n")
    kinds = ["winner", "top5", "top10", "top20", "make_cut"]
    mk = kmk[kmk.kind.isin(kinds)].copy()
    mk["code"] = mk.event_ticker.map(book_code)
    mk["player"] = mk.yes_sub_title.str.strip()
    have = set(c.ticker)
    # expected size of a fair 'top N including ties' book, from ESPN 2016+
    r = res.merge(ev[["event_id", "season", "scoring"]])
    r = r[(r.scoring == "Medal") & (r.season >= 2016)]
    pos = pd.to_numeric(r.position_display.str.replace("T", ""), errors="coerce")
    fair = {f"top{n}": r.assign(y=pos <= n).groupby("event_id").y.sum().mean() for n in (5, 10, 20)}
    fair["make_cut"] = r.assign(y=r.status != "STATUS_CUT").groupby("event_id").y.sum().mean()
    fair["winner"] = 1.0
    rows, viol = [], []
    for _, e in m.iterrows():
        code = book_code(e.event_ticker)
        x = mk[(mk.code == code) & mk.ticker.isin(have)]
        if x.kind.nunique() < 3:
            continue
        w = round_windows(rounds, e.espn_id)
        if w.empty:
            continue
        mids, bids, asks = {}, {}, {}
        for kind, g in x.groupby("kind"):
            cc = c[c.ticker.isin(g.ticker)]
            bid, ask = quote_grid(cc.assign(event_ticker="x"), "x")
            if bid.empty:
                continue
            ren = dict(zip(g.ticker, g.player))
            bid, ask = bid.rename(columns=ren), ask.rename(columns=ren)
            keep = ~bid.columns.duplicated()
            bids[kind], asks[kind] = bid.loc[:, keep], ask.loc[:, keep]
            mids[kind] = (bids[kind] + asks[kind]) / 2
        starts = w.set_index("round").start
        for rnd, t0 in starts.items():
            t = t0 - pd.Timedelta(hours=1)
            snap = {}
            for kind in mids:
                idx = mids[kind].index[mids[kind].index <= t]
                if len(idx) == 0:
                    continue
                snap[kind] = (mids[kind].loc[idx.max()], bids[kind].loc[idx.max()],
                              asks[kind].loc[idx.max()])
            for kind, (mid, _, _) in snap.items():
                rows.append(dict(event=code, point=f"before R{int(rnd)}", kind=kind,
                                 sum_mid=mid.sum(), quoted=mid.count(), fair=fair[kind]))
            # executable violations of P(win) <= P(top5) <= P(top10) <= P(top20) (<= make cut)
            ladder = [k for k in kinds if k in snap]
            for lo_k, hi_k in zip(ladder, ladder[1:]):
                b_lo, a_hi = snap[lo_k][1], snap[hi_k][2]
                both = pd.concat([b_lo.rename("bid_lo"), a_hi.rename("ask_hi")], axis=1).dropna()
                both = both[both.bid_lo > both.ask_hi]
                for player, v in both.iterrows():
                    viol.append(dict(event=code, point=f"before R{int(rnd)}", lower=lo_k,
                                     higher=hi_k, player=player, bid_lower=v.bid_lo,
                                     ask_higher=v.ask_hi, gap_c=100 * (v.bid_lo - v.ask_hi)))
    if not rows:
        print("(no events with candles for several market types yet)\n")
        return
    t = pd.DataFrame(rows)
    out = t.groupby(["kind", "point"]).agg(events=("event", "nunique"), median_sum_mid=("sum_mid", "median"),
                                           fair_sum=("fair", "first"), median_quoted=("quoted", "median"))
    print("Sum of mid prices across players at each snapshot, vs the expected number of players "
          "paid out ('top N including ties' pays every tied player in full; fair sizes from ESPN "
          "2016+).\n")
    print(md(out.reset_index()))
    print()
    v = pd.DataFrame(viol)
    print(f"Executable ladder violations (bid of the narrower outcome above the ask of the wider "
          f"one, at hourly closes): {len(v)}\n")
    if len(v):
        print(md(v.sort_values("gap_c", ascending=False).head(15)))
        print()


def _key(s: pd.Series) -> pd.Series:
    return (s.str.normalize("NFKD").str.encode("ascii", "ignore").str.decode("ascii")
            .str.lower().str.replace(r"[^a-z]", "", regex=True))


def market_vs_b0(kmk: pd.DataFrame, c: pd.DataFrame, m: pd.DataFrame, res: pd.DataFrame,
                 beta: float = 3.384, c0: float = 4.4) -> None:
    """Kalshi winner prices vs B0 on the same hourly ESPN snapshots (time-averaged log loss)."""
    from pgasim.models.baselines import b0_probs, winner_log_loss
    print("## 7. Market vs the naive leaderboard baseline (B0) on the same snapshots\n")
    snaps = pd.read_parquet(P / "snapshots_1h.parquet")
    snaps = snaps[snaps.event_id.isin(m.espn_id)]
    win = kmk[kmk.kind == "winner"]
    names = res[["event_id", "player_id", "name"]].assign(key=lambda d: _key(d.name))
    rows, panel = [], []
    for _, r in m.iterrows():
        s = snaps[snaps.event_id == r.espn_id]
        if s.empty:
            continue
        bid, ask = quote_grid(c, r.event_ticker)
        if bid.empty:
            continue
        mid = (bid + ask) / 2
        tk = win[win.event_ticker == r.event_ticker][["ticker", "yes_sub_title"]]
        tk = tk.assign(key=_key(tk.yes_sub_title)).merge(
            names[names.event_id == r.espn_id], on="key")
        tk = tk.drop_duplicates("ticker").drop_duplicates("player_id", keep=False)
        mid = mid[[t for t in tk.ticker if t in mid.columns]]
        mid.columns = tk.set_index("ticker").loc[mid.columns, "player_id"].to_numpy()
        times = s.time.drop_duplicates().sort_values()
        times = times[(times >= mid.index.min()) & (times <= mid.index.max())]
        if len(times) < 10:
            continue
        g = mid.reindex(mid.index.union(times)).ffill().loc[times]
        long = g.stack().rename("mid").reset_index()
        long.columns = ["time", "player_id", "mid"]
        x = s[s.time.isin(times)].merge(long, on=["time", "player_id"], how="left")
        x["b0"] = b0_probs(x, beta, c0)
        # market: power de-vig over alive players with a quote; unquoted alive players get floor
        x["mkt"] = 0.0
        for t, gg in x.groupby("time"):
            ok = gg.alive & gg.mid.notna()
            if ok.sum() >= 5:
                x.loc[gg.index[ok], "mkt"] = power_devig(gg.mid[ok].to_numpy())
        x["event_ticker"] = r.event_ticker
        panel.append(x[["event_ticker", "event_id", "time", "player_id", "alive", "won", "to_par",
                        "holes_left", "mid", "mkt", "b0"]])
        matched = (x[x.won].mkt > 0).mean()     # winner quoted AND a market exists at that hour
        rows.append(dict(event_ticker=r.event_ticker, name=r.espn_name, snapshots=len(times),
                         winner_quoted=matched,
                         b0=winner_log_loss(x, x.b0.to_numpy()).iloc[0],
                         market=winner_log_loss(x, x.mkt.to_numpy()).iloc[0]))
    t = pd.DataFrame(rows)
    if t.empty:
        print("(none)\n")
        return
    t = t[t.winner_quoted > 0.9]
    t["season"] = season_of(t.event_ticker)
    out = t.groupby("season").agg(events=("b0", "size"), b0=("b0", "mean"), market=("market", "mean"))
    out["market_vs_b0"] = out.market / out.b0 - 1
    print("Time-averaged winner log loss over hourly snapshots during play (each event equal), "
          "market = power-de-vigged mid carried forward. B0 fitted on 2016-2023 only.\n")
    print(md(out.reset_index()))
    gap = (t.b0 - t.market).to_numpy()
    rng = np.random.default_rng(0)
    bs = [rng.choice(gap, len(gap)).mean() for _ in range(5000)]
    print(f"\nmarket better than B0 in {(gap > 0).mean():.1%} of {len(gap)} events; B0 - market "
          f"{gap.mean():.3f} nats (95% event bootstrap CI {np.percentile(bs, 2.5):.3f} .. "
          f"{np.percentile(bs, 97.5):.3f})")
    print()
    t.to_parquet(P / "audit_market_vs_b0.parquet", index=False)
    pd.concat(panel).to_parquet(P / "market_panel_1h.parquet", index=False)


if __name__ == "__main__":
    main()

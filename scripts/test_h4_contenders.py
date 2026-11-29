"""Pre-registered H4 (docs/PREREGISTRATION.md): lesser-known contenders (OWGR rank > 20) priced
3-10c in Kalshi winner markets, bought at the ask while within 3 strokes of the lead.

usage: python -m scripts.test_h4_contenders   -> data/processed/h4_contenders.parquet (all entries)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.markets.audit import phase_of, quote_grid, round_windows
from pgasim.markets.backtest import fee
from pgasim.names import match

P = REPO / "data" / "processed"
LO, HI = 0.03, 0.10
ORDER = 100


def fee_pc(p: float) -> float:
    return fee(p, ORDER) / ORDER


def owgr_rank(ev: pd.DataFrame) -> pd.DataFrame:
    """event_id, player_id, rank: latest OWGR week ending >= 1 day before the event (21-day window)."""
    op = pd.read_parquet(P / "owgr_players.parquet").dropna(subset=["owgr_id"])
    op["owgr_id"] = op.owgr_id.astype("int64")
    wk = pd.read_parquet(P / "owgr_weekly.parquet")
    wk["owgr_id"] = wk.owgr_id.astype("int64")
    wk["asof"] = wk.week_end.astype("datetime64[us, UTC]")
    res = pd.read_parquet(P / "results.parquet")[["event_id", "player_id"]]
    x = res[res.event_id.isin(ev.event_id)].merge(ev[["event_id", "start"]]).merge(op[["player_id", "owgr_id"]])
    x["asof"] = (x.start - pd.Timedelta(days=1)).astype("datetime64[us, UTC]")
    j = pd.merge_asof(x.sort_values("asof"), wk[["owgr_id", "asof", "rank"]].sort_values("asof"),
                      on="asof", by="owgr_id", direction="backward", tolerance=pd.Timedelta(days=21))
    return j.dropna(subset=["rank"])[["event_id", "player_id", "rank"]]


def entries_for_event(e, snaps, bid, ask, raw, tick, rounds, ranks, payout) -> list[dict]:
    w = round_windows(rounds, e.event_id)
    if w.empty or 1 not in set(w["round"]):
        return []
    starts = w.set_index("round").start
    t_lo = starts[1]
    t_hi = starts.get(4, snaps.time.max() + pd.Timedelta(hours=1))
    times = sorted(t for t in snaps.time.unique() if t.minute == 0 and t_lo <= t < t_hi)
    phase = phase_of(pd.Series(times, index=times), w)
    last_snap = snaps.time.max()
    st_times = np.array(sorted(snaps.time.unique()))
    rk = ranks.set_index("player_id")["rank"]
    by_t = {t: g.set_index("player_id") for t, g in snaps.groupby("time")}
    rows = []
    for t in times:
        if phase[t] not in ("R1", "R2", "R3") or t not in ask.index:
            continue
        now = by_t[t]
        # state one hour before t (latest snapshot at or before t - 1 h)
        i = np.searchsorted(st_times, t - pd.Timedelta(hours=1), side="right") - 1
        if i < 0:
            continue
        s = by_t[st_times[i]]
        a = s[s.alive]
        if a.empty:
            continue
        lead = a.to_par.min()
        for pid, r in a.iterrows():
            if pid not in now.index or not now.loc[pid, "alive"] or r.holes < 9:
                continue
            m = tick.get(pid)
            if m is None or m not in ask.columns:
                continue
            px = ask.at[t, m]
            if not (pd.notna(px) and LO <= px <= HI):
                continue
            # fill: next hour's candle trades at or below the ask
            nxt = raw[(raw.ticker == m) & (raw.time == t + pd.Timedelta(hours=1))]
            if nxt.empty or not (nxt.ask_low.iloc[0] <= px):
                continue
            t_exit = min(t + pd.Timedelta(hours=12), last_snap.floor("h"))
            b_exit = bid[m].asof(t_exit) if t_exit >= bid.index.min() else np.nan
            b_exit = 0.0 if pd.isna(b_exit) else float(b_exit)
            pos = 1 + int((a.to_par < r.to_par).sum())
            rows.append(dict(
                event_id=e.event_id, event_ticker=e.event_ticker, season=e.season, time=t,
                round=int(phase[t][1]), player_id=pid, rank=float(rk.get(pid, np.nan)), ask=px,
                behind=float(r.to_par - lead), pos=pos, rnd_to_par=float(r.rnd_to_par),
                rnd_holes=int(r.rnd_holes), cur_round=int(r["round"]),
                payout=payout.get(m, 0.0), exit_bid=b_exit,
                net_hold=payout.get(m, 0.0) - px - fee_pc(px),
                net_drift=b_exit - px - fee_pc(px) - (fee_pc(b_exit) if b_exit > 0 else 0.0)))
    return rows


def summarize(d: pd.DataFrame, label: str, rng) -> None:
    if d.empty:
        print(f"{label:58s} n=   0")
        return
    by = {e: g for e, g in d.groupby("event_id")}
    ev = list(by)
    bs_h, bs_d = [], []
    for _ in range(5000):
        x = pd.concat([by[e] for e in rng.choice(ev, len(ev))])
        bs_h.append(x.net_hold.mean())
        bs_d.append(x.net_drift.mean())
    ret = d.net_hold.sum() / (d.ask + d.ask.map(fee_pc)).sum()
    print(f"{label:58s} n={len(d):4d} ev={len(ev):3d} wins={int((d.payout > 0).sum()):2d} "
          f"ask={d.ask.mean():.3f}  hold {d.net_hold.mean():+.4f} [{np.percentile(bs_h, 2.5):+.4f}, "
          f"{np.percentile(bs_h, 97.5):+.4f}] return {ret:+.0%}  drift {d.net_drift.mean():+.4f} "
          f"[{np.percentile(bs_d, 2.5):+.4f}, {np.percentile(bs_d, 97.5):+.4f}]")


def main() -> None:
    ok = pd.read_parquet(P / "audit_market_vs_b0.parquet")
    ok = ok[ok.winner_quoted > 0.9][["event_ticker"]]
    panel = pd.read_parquet(P / "market_panel_1h.parquet", columns=["event_ticker", "event_id"]).drop_duplicates()
    evs = pd.read_parquet(P / "events.parquet")[["event_id", "start", "season"]]
    ev = ok.merge(panel).merge(evs)
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet")
    c = c[c.event_ticker.isin(ev.event_ticker)]
    snaps_all = pd.read_parquet(P / "snapshots_1h.parquet")
    rounds = pd.read_parquet(P / "rounds.parquet")
    res = pd.read_parquet(P / "results.parquet")[["event_id", "player_id", "name"]]
    ranks = owgr_rank(ev)
    rows = []
    for e in ev.itertuples(index=False):
        mk = kmk[kmk.event_ticker == e.event_ticker]
        tick = {v: k for k, v in match(res[res.event_id == e.event_id], mk).items()}   # pid -> ticker
        payout = dict(zip(mk.ticker, (mk.result == "yes").astype(float)))
        bid, ask = quote_grid(c, e.event_ticker)
        if ask.empty:
            continue
        snaps = snaps_all[snaps_all.event_id == e.event_id]
        rows += entries_for_event(e, snaps, bid, ask, c[c.event_ticker == e.event_ticker], tick,
                                  rounds, ranks[ranks.event_id == e.event_id], payout)
    d = pd.DataFrame(rows)
    d["lesser"] = d["rank"].isna() | (d["rank"] > 20)
    d.to_parquet(P / "h4_contenders.parquet", index=False)

    def first(x):
        return x.sort_values("time").drop_duplicates(["event_id", "player_id", "round"])

    rng = np.random.default_rng(0)
    groups = {
        "PRIMARY: OWGR > 20, within 3 of the lead": d.lesser & (d.behind <= 3),
        "(a) OWGR top 20, within 3": ~d.lesser & (d.behind <= 3),
        "(b) OWGR > 20, NOT within 3": d.lesser & (d.behind > 3),
        "(c1) OWGR > 20, within 5": d.lesser & (d.behind <= 5),
        "(c2) OWGR > 20, top 10 incl. ties": d.lesser & (d.pos <= 10),
        "(c3) OWGR > 20, round <= -3 after 9+ holes of it": d.lesser & (d.rnd_to_par <= -3) & (d.rnd_holes >= 9),
    }
    print(f"H4: entries at the ask {LO:.0%}-{HI:.0%}, one contract each, fee for {ORDER}-contract orders. "
          "Net per contract: hold = payout - ask - fee; drift = bid 12 h later - ask - fees. "
          "95 % CIs resample events.\n")
    for name, sel in groups.items():
        x = first(d[sel])
        summarize(x, name, rng)
        if name.startswith("PRIMARY"):
            for season, g in x.groupby("season"):
                summarize(g, f"   season {season}", rng)
            for rnd, g in x.groupby("round"):
                summarize(g, f"   round {rnd}", rng)


if __name__ == "__main__":
    main()

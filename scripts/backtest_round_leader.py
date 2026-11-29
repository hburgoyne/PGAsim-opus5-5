"""Pre-registered H2 backtest: trade Kalshi round-leader markets with the model blend, plus the
placebos. Rules: docs/PREREGISTRATION.md (H2) and pgasim/markets/backtest.py.

usage: python -m scripts.backtest_round_leader [bankroll]
Needs data/processed/round_leader_vs_market_2026.parquet (scripts/compare_round_leader.py).
"""
from __future__ import annotations

import math
import sys

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.markets.backtest import KELLY, MAX_DEPLOYED, FILL_SHARE, EDGE, Book, audit_book, fee_pc, kelly_targets

P = REPO / "data" / "processed"
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")
W_BLEND, K_SHARP = 0.623, 1.210        # fitted on the fit half (log loss), see H2


def signals(d: pd.DataFrame, w_blend: float = W_BLEND, k_sharp: float = K_SHARP) -> pd.DataFrame:
    key = [d.event_id.values, d.target.values, d.time.values]

    def norm(q):
        q = np.where(d.alive & (d.mkt > 0), np.maximum(q, 1e-6), 0.0)
        return q / pd.Series(q).groupby(key).transform("sum").replace(0, np.nan).values

    d = d.sort_values(["event_id", "target", "player_id", "time"]).copy()
    # stale simulator = the latest snapshot at or before t - 1 h. Before the round nothing has been
    # played, so the hour-old simulator equals the fresh one (pre_round). Otherwise, with no
    # snapshot an hour or more earlier, there is no stale signal (was: the fresh simulator).
    prev = d[["event_id", "target", "player_id", "time", "p"]].rename(columns={"p": "p_stale"})
    prev["time"] = prev.time + pd.Timedelta(hours=1)
    d = pd.merge_asof(d.sort_values("time"), prev.sort_values("time"), on="time",
                      by=["event_id", "target", "player_id"], direction="backward")
    d = d.sort_values(["event_id", "target", "player_id", "time"]).reset_index(drop=True)
    stale = d.p_stale.copy()
    if "pre_round" in d:
        stale = stale.where(~d.pre_round.astype(bool), d.p)
    stale_ok = stale.notna().groupby([d.event_id.values, d.target.values, d.time.values]).transform("all").values
    lm, ls = np.log(np.maximum(d.mkt, 1e-9)), np.log(np.maximum(d.p, 1e-9))
    key = [d.event_id.values, d.target.values, d.time.values]
    d["blend"] = norm(np.exp((1 - w_blend) * lm + w_blend * ls))
    d["market"] = norm(d.mkt)
    d["sharpened"] = norm(np.maximum(d.mkt, 1e-12) ** k_sharp)
    d["stale_blend"] = np.where(stale_ok, norm(np.exp((1 - w_blend) * lm + w_blend *
                                                      np.log(np.maximum(stale.fillna(d.p), 1e-9)))), np.nan)
    d["sim"] = norm(d.p)
    return d


def run_round(x: pd.DataFrame, c: pd.DataFrame, sig: str, bankroll: float,
              exit_rule: str = "flip", skip_done: bool = True) -> tuple[float, Book]:
    """Backtest one event-round (or event). exit_rule: 'flip' = sell only when the edge has
    flipped (H2/H3); 'converge' = also sell once the market has reached the model (H3b)."""
    book = Book(bankroll)
    tick = x.ticker.dropna().unique()
    cc = c[c.ticker.isin(tick)].sort_values("time")
    by_t = {t: g for t, g in cc.groupby("time")}
    times = sorted(x.time.unique())
    if skip_done and "round_done" not in x:
        raise ValueError("round_done column missing: re-run eval_round_leader and compare_round_leader")
    used = {}                                      # (candle time, ticker) -> contracts filled
    for t in times:
        s = x[(x.time == t) & x.ticker.notna()]
        # never decide once the estimated state says the round is over (the estimate can run
        # ahead of the real finish and know the result before the market: KNOWN_ISSUES #5)
        if skip_done and "round_done" in s and s.round_done.astype(bool).any():
            continue
        # a missing signal is no signal (was: p = 0, i.e. buy NO on everyone)
        s = s[s[sig].notna()]
        # last candle per ticker as a whole row (groupby.last() mixes columns across candles)
        last = cc[cc.time <= t].groupby("ticker").tail(1).set_index("ticker")
        s = s[s.ticker.isin(last.index)]
        if s.empty:
            continue
        q = last.loc[s.ticker]
        bid, ask = q.bid_close.fillna(0).to_numpy(), q.ask_close.fillna(1).to_numpy()
        p = s[sig].to_numpy()
        mk = s.ticker.to_numpy()
        # first candle whose whole hour lies after t (candle time = end of its hour), so the
        # off-hour pre-round decision (tee time - 1 h) can fill too
        t_fill = (t + pd.Timedelta(hours=1)).ceil("h")
        nxt = by_t.get(t_fill)
        nxt = nxt.set_index("ticker") if nxt is not None else None

        def fill(m, side, action, n, price):
            """Next-hour fill rule; returns contracts filled. At most FILL_SHARE of the hour's
            volume per market across all legs (YES and NO orders draw on the same trades)."""
            if nxt is None or m not in nxt.index or n <= 0:
                return 0
            r = nxt.loc[m]
            vol = float(r.volume or 0)
            if side == "yes":
                ok = (r.ask_low <= price) if action == "buy" else (r.bid_high >= price)
            else:   # NO buy at 1 - bid  <=> YES sell at bid; NO sell at 1 - ask <=> YES buy at ask
                ok = (r.bid_high >= 1 - price) if action == "buy" else (r.ask_low <= 1 - price)
            if not ok or not np.isfinite(vol):
                return 0
            k = int(min(n, math.floor(FILL_SHARE * vol) - used.get((t_fill, m), 0)))
            if k <= 0:
                return 0
            used[(t_fill, m)] = used.get((t_fill, m), 0) + k
            book.trade(t, m, side, action, k, price)
            return k

        # exits: edge flipped (always), or market converged to the model (exit_rule='converge')
        for i, m in enumerate(mk):
            if book.yes.get(m, 0) > 0 and bid[i] > 0:
                flipped = p[i] < bid[i] - fee_pc(bid[i]) - EDGE
                if flipped or (exit_rule == "converge" and bid[i] >= p[i]):
                    fill(m, "yes", "sell", book.yes[m], bid[i])
            if book.no.get(m, 0) > 0 and ask[i] < 1:
                flipped = (1 - p[i]) < (1 - ask[i]) - fee_pc(1 - ask[i]) - EDGE
                if flipped or (exit_rule == "converge" and (1 - ask[i]) >= (1 - p[i])):
                    fill(m, "no", "sell", book.no[m], 1 - ask[i])
        # entries: fractional Kelly on the Kelly sub-bankroll, capped by the deployment limit
        held_y = np.array([book.yes.get(m, 0) for m in mk], float)
        held_n = np.array([book.no.get(m, 0) for m in mk], float)
        kcash = KELLY * bankroll - book.cost
        room = MAX_DEPLOYED * bankroll - book.cost
        if kcash <= 0 or room <= 0:
            continue
        dy, dn = kelly_targets(p, ask, bid, held_y, held_n, kcash)
        cost = (dy * (ask + 0.07 * ask * (1 - ask))).sum() + (dn * ((1 - bid) + 0.07 * bid * (1 - bid))).sum()
        scale = min(1.0, room / cost) if cost > 0 else 0.0
        for i, m in enumerate(mk):
            fill(m, "yes", "buy", int(dy[i] * scale), ask[i])
            fill(m, "no", "buy", int(dn[i] * scale), 1 - bid[i])
    # settle: YES pays 1/N (rounded down to the cent) to tied leaders
    y = x.drop_duplicates("ticker").set_index("ticker").y
    pay = {m: math.floor(100 * v + 1e-9) / 100 for m, v in y.items() if pd.notna(m)}
    book.settle(pay)
    audit_book(book, bankroll)
    return book.cash / bankroll - 1, book


def main(bankroll: float, panel=None, out=None) -> None:
    d = pd.read_parquet(panel or P / "round_leader_vs_market_2026.parquet")
    d = signals(d)
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet",
                        filters=[("series", "in", ["KXPGAR1LEAD", "KXPGAR2LEAD", "KXPGAR3LEAD"])])
    rows = []
    for sig in ("blend", "market", "sharpened", "stale_blend", "sim"):
        for (eid, tgt), x in d.groupby(["event_id", "target"]):
            R, book = run_round(x, c, sig, bankroll)
            buys = [r for r in book.ledger if r[3] == "buy"]
            rows.append(dict(signal=sig, event_id=eid, target=tgt, half="test" if x.start.iloc[0] >= SPLIT else "fit",
                             R=R, n_fills=len(buys), contracts=sum(r[4] for r in buys),
                             staked=sum(r[4] * r[5] + r[6] for r in buys), fees=sum(r[6] for r in book.ledger)))
        print(sig, "done", flush=True)
    t = pd.DataFrame(rows)
    t["G"] = np.log1p(t.R)
    t.to_parquet(out or P / f"h2_backtest_{int(bankroll)}.parquet", index=False)
    rng = np.random.default_rng(0)
    print(f"\nbankroll ${bankroll:,.0f} per event-round")
    for (half, sig), g in t.groupby(["half", "signal"]):
        bs = [rng.choice(g.G.to_numpy(), len(g)).mean() for _ in range(5000)]
        drop = g.G.drop(g.G.idxmax()).mean()
        print(f"{half:4s} {sig:12s} n={len(g):2d} G={g.G.mean():+.4f} CI=[{np.percentile(bs, 2.5):+.4f}, "
              f"{np.percentile(bs, 97.5):+.4f}] w/o best={drop:+.4f} traded rounds={int((g.n_fills > 0).sum()):2d} "
              f"fills/round={g.n_fills.mean():5.1f} staked=${g.staked.mean():7.0f} fees=${g.fees.mean():5.1f}")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 1000.0)

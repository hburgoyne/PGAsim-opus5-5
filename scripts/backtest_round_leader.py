"""Pre-registered H2 backtest: trade Kalshi round-leader markets with the model blend, plus the
placebos. Rules: docs/PREREGISTRATION.md (H2) and pgasim/markets/backtest.py.

usage: python -m scripts.backtest_round_leader [bankroll] [--sensitivity strict|slip1|guard3]
                                               [--exclude-suspect]
Needs data/processed/round_leader_vs_market_2026.parquet (scripts/compare_round_leader.py).
Writes data/processed/h2_backtest_<bankroll>[_<sensitivity>][_xs].parquet and prints G per half and
signal. --exclude-suspect drops the event-rounds whose whole round the T1 suspension rule delays
(`pgasim.data.timing.suspect_table`; T1 exclusion sensitivity, reported next to the full run). Execution and universe follow the H2c correction (docs/PREREGISTRATION.md): fills need a
trade at or through the limit in the next hour, capped by the smaller of the last and the fill
hour's volume; markets count only once > 100 contracts traded; quoted signals sum to 1 - U.
"""
from __future__ import annotations

import math
import sys

import numpy as np
import pandas as pd

from pgasim.data.snapshots import timing_tag
from pgasim.http import REPO
import pgasim.markets.backtest as BT
from pgasim.markets.audit import power_devig
from pgasim.markets.backtest import (EDGE, KELLY, MAX_DEPLOYED, MIN_VOLUME, Book, contracts, fee_pc,
                                     fill_price, fillable, kelly_targets)

P = REPO / "data" / "processed"
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")
W_BLEND, K_SHARP = 0.623, 1.210        # fitted on the fit half (log loss), see H2


def _cumvol(candles: pd.DataFrame | None, tickers) -> pd.DataFrame:
    """Cumulative contracts traded per market through each candle (ticker, time, cumvol)."""
    tickers = [t for t in pd.unique(pd.Series(tickers).dropna())]
    if candles is None:
        candles = pd.read_parquet(P / "kalshi_candles_60m.parquet", columns=["ticker", "time", "volume"],
                                  filters=[("ticker", "in", tickers)]) if tickers else None
    if candles is None or candles.empty:
        return pd.DataFrame(dict(ticker=pd.Series(dtype=object), time=pd.Series(dtype="datetime64[ns, UTC]"),
                                 cumvol=pd.Series(dtype=float)))
    c = candles[candles.ticker.isin(tickers)][["ticker", "time", "volume"]].sort_values(["ticker", "time"])
    c = c.assign(cumvol=c.volume.fillna(0).groupby(c.ticker).cumsum())   # NaN must not break the sum
    return c[["ticker", "time", "cumvol"]]


def signals(d: pd.DataFrame, w_blend: float = W_BLEND, k_sharp: float = K_SHARP,
            candles: pd.DataFrame | None = None, min_volume: float | None = MIN_VOLUME,
            keep_mass: bool = True) -> pd.DataFrame:
    """Signal columns (blend, market, sharpened, stale_blend, sim) per (event, target, time).

    H2c: (3) a market is usable at t only if more than `min_volume` contracts traded in candles
    ending at or before t; the market is re-de-vigged over usable alive markets (>= 5 needed);
    min_volume=None keeps the panel's `mkt` (pre-H2c universe). (4) keep_mass: the quoted signal
    sums to 1 - U, U = model probability of alive players outside the usable set (U is stored
    in column `U`); keep_mass=False renormalises to 1 (pre-H2c).
    `candles` (ticker, time, volume) are read from kalshi_candles_60m when not given."""
    d = d.sort_values(["event_id", "target", "player_id", "time"]).copy()
    key = [d.event_id.values, d.target.values, d.time.values]
    if min_volume is not None:
        cv = _cumvol(candles, d.ticker)
        # positional row ids: independent of the index's name, uniqueness or a column "index"
        dd = d[["ticker", "time"]].assign(_pos=np.arange(len(d))).dropna(subset=["ticker"]).sort_values("time")
        cv = cv.assign(time=cv.time.astype(dd.time.dtype)).sort_values("time")
        m = pd.merge_asof(dd, cv, on="time", by="ticker", direction="backward")
        cum = np.zeros(len(d))
        cum[m._pos.to_numpy()] = m.cumvol.fillna(0).to_numpy()
        d["cumvol"] = cum
        use = d.alive.astype(bool) & d.mid.notna() & (d.cumvol > min_volume)
        mkt = np.zeros(len(d))
        pos = np.flatnonzero(use.to_numpy())
        if len(pos):
            grp = pd.Series(pos).groupby([k[pos] for k in key]).agg(list)
            mid = d.mid.to_numpy(float)
            for ix in grp:
                if len(ix) >= 5:
                    mkt[ix] = power_devig(mid[ix])
        d["mkt"] = mkt
    inq = (d.alive.astype(bool) & (d.mkt > 0)).to_numpy()
    U = pd.Series(np.where(d.alive.astype(bool).to_numpy() & ~inq, d.p.fillna(0).to_numpy(), 0.0)) \
        .groupby(key).transform("sum").to_numpy()
    d["U"] = U
    target = np.clip(1 - U, 0.0, 1.0) if keep_mass else 1.0

    def norm(q):
        q = np.where(inq, np.maximum(q, 1e-6), 0.0)
        return q / pd.Series(q).groupby(key).transform("sum").replace(0, np.nan).to_numpy() * target

    g = d.groupby(["event_id", "target", "player_id"])
    stale = g.p.shift(1).where(g.time.diff() == pd.Timedelta(hours=1))
    lm, ls = np.log(np.maximum(d.mkt, 1e-9)), np.log(np.maximum(d.p, 1e-9))
    d["blend"] = norm(np.exp((1 - w_blend) * lm + w_blend * ls))
    d["market"] = norm(d.mkt)
    d["sharpened"] = norm(np.maximum(d.mkt, 1e-12) ** k_sharp)
    d["stale_blend"] = norm(np.exp((1 - w_blend) * lm + w_blend * np.log(np.maximum(stale.fillna(d.p), 1e-9))))
    d["sim"] = norm(d.p)
    return d


def run_round(x: pd.DataFrame, c: pd.DataFrame, sig: str, bankroll: float,
              exit_rule: str = "flip", sides: str = "both",
              max_unmatched: float | None = None) -> tuple[float, Book]:
    """Backtest one event-round (or event). exit_rule: 'flip' = sell only when the edge has
    flipped (H2/H3); 'converge' = also sell once the market has reached the model (H3b).
    sides: 'both' (registered rules) or 'yes' / 'no' to buy only one side (exploratory).
    max_unmatched: if set (H2c sensitivity, e.g. 0.03 as in the live engine), no decision at a
    time when unquoted alive players hold more than that much model probability (column U).
    Only markets with a usable signal (> 0, see signals) are traded at t. Fills follow
    pgasim.markets.backtest.fillable (FILL_RULE / SLIPPAGE switches there)."""
    book = Book(bankroll)
    tick = x.ticker.dropna().unique()
    cc = c[c.ticker.isin(tick)].sort_values("time")
    per_tk = {m: g.reset_index(drop=True) for m, g in cc.groupby("ticker")}
    times = sorted(x.time.unique())
    for t in times:
        s = x[(x.time == t) & x.ticker.notna()]
        if max_unmatched is not None and len(s) and "U" in s and s.U.iloc[0] > max_unmatched:
            continue
        s = s[s[sig].fillna(0) > 0]
        last = cc[cc.time <= t].groupby("ticker").last()
        s = s[s.ticker.isin(last.index)]
        if s.empty:
            continue
        q = last.loc[s.ticker]
        bid, ask = q.bid_close.fillna(0).to_numpy(), q.ask_close.fillna(1).to_numpy()
        p = s[sig].fillna(0).to_numpy()
        mk = s.ticker.to_numpy()

        def fill(m, side, action, n, price):
            """H2c fill rule (shared with HistoricalFeed.fillable); returns contracts filled."""
            if n <= 0:
                return 0
            k = min(int(n), fillable(side, action, price, per_tk.get(m), t))
            if k <= 0:
                return 0
            book.trade(t, m, side, action, k, fill_price(action, price))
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
        dy, dn = kelly_targets(p, ask, bid, held_y, held_n, kcash, sides)
        cost = (dy * (ask + 0.07 * ask * (1 - ask))).sum() + (dn * ((1 - bid) + 0.07 * bid * (1 - bid))).sum()
        scale = min(1.0, room / cost) if cost > 0 else 0.0
        for i, m in enumerate(mk):
            fill(m, "yes", "buy", contracts(dy[i] * scale), ask[i])
            fill(m, "no", "buy", contracts(dn[i] * scale), 1 - bid[i])
    # settle: YES pays 1/N (rounded down to the cent) to tied leaders
    y = x.drop_duplicates("ticker").set_index("ticker").y
    pay = {m: math.floor(100 * v + 1e-9) / 100 for m, v in y.items() if pd.notna(m)}
    book.settle(pay)
    total = bankroll + sum(r[-1] for r in book.ledger)
    assert abs(total - book.cash) < 1e-6, "ledger does not reconcile"
    return book.cash / bankroll - 1, book


SENSITIVITIES = {           # H2c sensitivities (reported, not pass criteria); "" = the rule itself
    "": {},
    "strict": dict(fill_rule="strict"),          # a trade strictly through the limit
    "slip1": dict(slippage=0.01),                # every fill 1c worse than the limit
    "guard3": dict(max_unmatched=0.03),          # no decision while unquoted players hold > 3 %
}


def apply_sensitivity(name: str) -> dict:
    """Set the module-level fill switches for sensitivity `name`; returns run_round kwargs."""
    o = SENSITIVITIES[name]
    BT.FILL_RULE = o.get("fill_rule", "through")
    BT.SLIPPAGE = o.get("slippage", 0.0)
    return {"max_unmatched": o["max_unmatched"]} if "max_unmatched" in o else {}


def parse_args(argv: list[str]) -> tuple[float, str, bool]:
    """[bankroll] [--sensitivity strict|slip1|guard3] [--exclude-suspect]"""
    bankroll, sens, xs = 1000.0, "", False
    it = iter(argv)
    for a in it:
        if a == "--exclude-suspect":
            xs = True
        elif a.startswith("--sensitivity"):
            sens = a.split("=", 1)[1] if "=" in a else next(it)
        else:
            bankroll = float(a)
    if sens not in SENSITIVITIES:
        raise SystemExit(f"unknown sensitivity {sens!r}; one of {sorted(k for k in SENSITIVITIES if k)}")
    return bankroll, sens, xs


def out_name(prefix: str, bankroll: float, sens: str, xs: bool) -> str:
    return f"{prefix}_{int(bankroll)}{'_' + sens if sens else ''}{'_xs' if xs else ''}{timing_tag()}.parquet"


def drop_suspect_rounds(d: pd.DataFrame) -> pd.DataFrame:
    """Rows of (event_id, target) event-rounds outside timing.suspect_table (T1 sensitivity)."""
    from pgasim.data.timing import suspect_table
    sus = suspect_table()
    bad = set(zip(sus.event_id.astype(str), sus["round"].astype(int)))
    keep = [(str(e), int(t)) not in bad for e, t in zip(d.event_id, d.target)]
    print(f"suspect rounds excluded: {len(bad)} listed, "
          f"{d[~np.array(keep)][['event_id', 'target']].drop_duplicates().shape[0]} in this panel")
    return d[np.array(keep)]


def main(bankroll: float, sens: str = "", xs: bool = False) -> None:
    kw = apply_sensitivity(sens)
    c = pd.read_parquet(P / "kalshi_candles_60m.parquet",
                        filters=[("series", "in", ["KXPGAR1LEAD", "KXPGAR2LEAD", "KXPGAR3LEAD"])])
    d = pd.read_parquet(P / f"round_leader_vs_market_2026{timing_tag()}.parquet")
    if xs:
        d = drop_suspect_rounds(d)
    d = signals(d, candles=c)
    rows = []
    for sig in ("blend", "market", "sharpened", "stale_blend", "sim"):
        for (eid, tgt), x in d.groupby(["event_id", "target"]):
            R, book = run_round(x, c, sig, bankroll, **kw)
            buys = [r for r in book.ledger if r[3] == "buy"]
            rows.append(dict(signal=sig, event_id=eid, target=tgt, half="test" if x.start.iloc[0] >= SPLIT else "fit",
                             R=R, n_fills=len(buys), contracts=sum(r[4] for r in buys),
                             staked=sum(r[4] * r[5] + r[6] for r in buys), fees=sum(r[6] for r in book.ledger),
                             redeemed=sum(r[4] for r in book.ledger if r[3] == "redeem")))
        print(sig, "done", flush=True)
    t = pd.DataFrame(rows)
    t["G"] = np.log1p(t.R)
    t.to_parquet(P / out_name("h2_backtest", bankroll, sens, xs), index=False)
    rng = np.random.default_rng(0)
    print(f"\nbankroll ${bankroll:,.0f} per event-round" + (f"; sensitivity {sens}" if sens else "")
          + ("; suspect rounds excluded" if xs else ""))
    for (half, sig), g in t.groupby(["half", "signal"]):
        bs = [rng.choice(g.G.to_numpy(), len(g)).mean() for _ in range(5000)]
        drop = g.G.drop(g.G.idxmax()).mean()
        print(f"{half:4s} {sig:12s} n={len(g):2d} G={g.G.mean():+.4f} CI=[{np.percentile(bs, 2.5):+.4f}, "
              f"{np.percentile(bs, 97.5):+.4f}] w/o best={drop:+.4f} traded rounds={int((g.n_fills > 0).sum()):2d} "
              f"fills/round={g.n_fills.mean():5.1f} staked=${g.staked.mean():7.0f} fees=${g.fees.mean():5.1f}")


if __name__ == "__main__":
    main(*parse_args(sys.argv[1:]))

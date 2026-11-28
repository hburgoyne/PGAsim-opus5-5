"""Live / replay engine: frame -> model probabilities, market probabilities, blend, paper trades.

Paper trading follows the pre-registered H2 rules (docs/PREREGISTRATION.md) on round-leader
markets: at each frame, for the round being played (or about to start), edge >= 1c after fees,
0.25 multi-outcome Kelly, at most 50 % of the bankroll deployed, limit orders at the current quote
that fill only if the market trades through them afterwards (feed.fillable), Kalshi taker fees,
exits when the edge flips. The bankroll compounds only when a round settles: each round's book
is sized off the bankroll after the previous round paid out. Winner markets get a separate
shadow book with the H3 rules (that test failed; it is shown for information only).
"""
from __future__ import annotations

import math
import pickle
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.markets.audit import power_devig
from pgasim.markets.backtest import EDGE, KELLY, MAX_DEPLOYED, Book, audit_book, fee_pc, kelly_targets
from pgasim.models.holes import SLOPE
from pgasim.models.roundsim import PRIOR_PAR, RoundState, simulate_leader
from pgasim.models.sim import Snapshot, cut_rule, simulate
from pgasim.models.skill import SkillParams

P = REPO / "data" / "processed"
W_ROUND, W_WIN = 0.623, 0.698          # blend weights (H2, H3), fitted on 2026 H1 / 2025
MAX_UNMATCHED = 0.03                   # no trading when unquoted alive players hold > 3 % (model)
PARS = (3, 4, 5)
SHRINK = 300.0
ORDER_TTL = pd.Timedelta(minutes=60)


@dataclass
class Order:
    t: pd.Timestamp
    book: str
    ticker: str
    side: str
    action: str
    n: int
    price: float
    label: str


@dataclass
class EngineState:
    bankroll: float = 1000.0
    winner_bankroll: float = 1000.0
    books: dict = field(default_factory=dict)         # "R1", "R2", "R3", "W" -> Book
    settled: dict = field(default_factory=dict)       # book -> dict(pnl, R, bankroll_after)
    orders: list = field(default_factory=list)
    alerts: list = field(default_factory=list)
    history: list = field(default_factory=list)       # per-frame probability snapshots


class Engine:
    def __init__(self, feed, ratings: pd.DataFrame, n_sims: int = 1500, bankroll: float = 1000.0,
                 seed: int = 0):
        """ratings: player_id -> pre (strokes gained per round), pre_w (effective rounds)."""
        self.feed = feed
        self.ev = feed.event
        self.rat = ratings
        self.sp = SkillParams()
        self.tables = pickle.load(open(P / "hole_tables.pkl", "rb"))
        self.n_sims = n_sims
        self.rng = np.random.default_rng(seed)
        self.s = EngineState(bankroll=bankroll, winner_bankroll=bankroll)
        self.prev_t = None
        self.markets: dict = {}            # ticker -> (player_id, round, kind) for every market seen

    # ------------------------------------------------------------------ persistence
    STATE_FIELDS = ("s", "markets", "prev_t", "rng")

    def save(self, path) -> None:
        """Full paper state (books with ledgers, settled rounds, pending orders, alerts), written
        atomically so a restart resumes exactly where it stopped."""
        from pathlib import Path
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(pickle.dumps({k: getattr(self, k) for k in self.STATE_FIELDS}))
        tmp.replace(path)

    def restore(self, path) -> None:
        """Raises if the file cannot be read: never silently start over from a fresh bankroll."""
        from pathlib import Path
        d = pickle.loads(Path(path).read_bytes())
        for k in self.STATE_FIELDS:
            setattr(self, k, d[k])

    # ------------------------------------------------------------------ state
    def player_state(self, f) -> pd.DataFrame:
        p = f.players.copy()
        h = f.holes.assign(rel=f.holes.strokes - f.holes.par)
        agg = h.groupby("player_id").agg(to_par=("rel", "sum"), holes=("rel", "size"))
        last_r = h.groupby("player_id")["round"].max()
        rnd = h.merge(last_r.rename("lr").reset_index(), on="player_id")
        rnd = rnd[rnd["round"] == rnd.lr].groupby("player_id").agg(rnd_holes=("rel", "size"),
                                                                    rnd_to_par=("rel", "sum"))
        p = p.join(agg, on="player_id").join(last_r.rename("round"), on="player_id").join(rnd, on="player_id")
        p[["to_par", "holes", "rnd_holes", "rnd_to_par"]] = p[["to_par", "holes", "rnd_holes", "rnd_to_par"]].fillna(0)
        p["round"] = p["round"].fillna(0).astype(int)
        p["pre"] = p.player_id.map(self.rat.pre).fillna(self.sp.prior_new)
        p["pre_w"] = p.player_id.map(self.rat.pre_w).fillna(0.0)
        # course scoring of an average player per hole, this event so far (shrunk to par)
        hl, tp, sk = p.holes.to_numpy(float), p.to_par.to_numpy(float), p.pre.to_numpy()
        self.mu_field = float((tp.sum() + (sk * hl).sum() / 18) / (hl.sum() + 1500.0))
        w = self.sp.k0 + p.pre_w
        g = hl * self.mu_field - tp
        p["skill"] = (p.pre * w + g) / (w + hl / 18)
        p["skill_sd"] = np.sqrt(self.sp.sd_round ** 2 / (w + hl / 18))
        return p.reset_index(drop=True)

    # ------------------------------------------------------------------ models
    def winner_probs(self, p: pd.DataFrame) -> pd.DataFrame:
        rule = cut_rule(self.ev.name, self.ev.season) if self.ev.has_cut else None
        cut_made = bool(rule and ((~p.alive) & (p.holes == 18 * rule[1])).any())
        snap = Snapshot(p.to_par.to_numpy(float), p.holes.to_numpy(float), p.alive.to_numpy(bool),
                        p.skill.to_numpy(), self.ev.n_rounds, rule, cut_made, self.mu_field,
                        p.skill_sd.to_numpy())
        o = simulate(snap, self.n_sims, self.rng, finish=True)
        return pd.DataFrame({k: v for k, v in o.items()}, index=p.player_id)

    def target_round(self, p: pd.DataFrame, f) -> int | None:
        """The round being played, or the next one if none is in progress (None after R3)."""
        alive = p[p.alive]
        if alive.empty:
            return None
        mid = alive[(alive.rnd_holes > 0) & (alive.rnd_holes < 18)]
        if len(mid):
            r = int(mid["round"].mode().iloc[0])
        else:
            r = int(alive.holes.min() // 18) + 1
        return r if r <= min(3, self.ev.n_rounds - 1) else None

    @staticmethod
    def _in_window(p: pd.DataFrame, f, target: int) -> bool:
        """H2's decision window: from 1 h before the round's first tee time to 11 h after it, and
        only while some alive player still has holes left in the round (estimated hole times can
        run ahead of the real finish, so a 'finished' state may know the result before the
        market does: KNOWN_ISSUES #5)."""
        tee = f.rounds.loc[f.rounds["round"] == target, "tee_time"].dropna()
        if tee.empty:
            return False
        ft = tee.min()
        if not (ft - pd.Timedelta(hours=1) <= f.time <= ft + pd.Timedelta(hours=11)):
            return False
        a = p[p.alive]
        return bool((a.holes < 18 * target).any())

    def round_leader_probs(self, p: pd.DataFrame, f, target: int) -> pd.Series:
        n = len(p)
        pars = self.ev.pars
        if len(pars) < 18:
            return pd.Series(np.nan, index=p.player_id)
        start = f.rounds.set_index(["player_id", "round"]).start_hole
        rem = np.zeros((n, target, 3))
        done = p.holes.to_numpy(int)
        pid = p.player_id.to_numpy()
        for i in range(n):
            for r in range(1, target + 1):
                played = int(np.clip(done[i] - 18 * (r - 1), 0, 18))
                if played >= 18:
                    continue
                sh = start.get((pid[i], r), 1)
                sh = 1 if pd.isna(sh) else int(sh)
                for hn in [((sh - 1 + k) % 18) + 1 for k in range(18)][played:]:
                    rem[i, r - 1, PARS.index(int(pars.get(hn, 4)))] += 1
        wave = -np.ones((n, target), int)
        wt = self._waves(f.rounds)
        for r in range(1, target + 1):
            ww = wt[wt["round"] == r].set_index("player_id").wave
            wave[:, r - 1] = ww.reindex(pid).fillna(-1).astype(int).to_numpy()
        h = f.holes.assign(rel=f.holes.strokes - f.holes.par)
        sk = p.set_index("player_id").skill
        h = h.assign(adj=h.rel + h.player_id.map(sk).fillna(0) * h.par.map(SLOPE))
        ev_par = {k: (h[h.par == par].adj.sum() + PRIOR_PAR[par] * SHRINK) / ((h.par == par).sum() + SHRINK)
                  for k, par in enumerate(PARS)}
        wv = wt.set_index(["player_id", "round"]).wave
        cond = np.zeros((target, 2, 3))
        for r in range(1, target + 1):
            hr = h[h["round"] == r]
            hr = hr.assign(w=[wv.get((q, r), 0) for q in hr.player_id])
            for w_ in (0, 1):
                for k, par in enumerate(PARS):
                    x = hr[(hr.w == w_) & (hr.par == par)].adj
                    cond[r - 1, w_, k] = (x.sum() + ev_par[k] * SHRINK) / (len(x) + SHRINK)
        st = RoundState(p.to_par.to_numpy(float), p.alive.to_numpy(bool), p.skill.to_numpy(), rem, wave, cond)
        return pd.Series(simulate_leader(st, self.tables, self.n_sims, self.rng), index=pid)

    @staticmethod
    def _waves(rounds: pd.DataFrame) -> pd.DataFrame:
        r = rounds.dropna(subset=["tee_time"]).copy()
        r["wave"] = 0
        for rd, g in r.groupby("round"):
            t = g.tee_time.sort_values()
            gaps = t.diff()
            if len(t) > 20 and gaps.max() >= pd.Timedelta(hours=2):
                r.loc[g.index, "wave"] = (g.tee_time >= t.loc[gaps.idxmax()]).astype(int)
        return r

    # ------------------------------------------------------------------ market
    @staticmethod
    def market_probs(q: pd.DataFrame, alive: pd.Series) -> pd.Series:
        """Power de-vig of usable mids over alive players (placeholder quotes dropped)."""
        q = q[q.player_id.map(alive).fillna(False).astype(bool)]
        ok = (q.ask < 1) & ~((q.bid <= 0) & (q.ask > 0.05)) & q.bid.notna() & q.ask.notna()
        q = q[ok]
        if len(q) < 5:
            return pd.Series(dtype=float)
        mid = ((q.bid + q.ask) / 2).to_numpy()
        return pd.Series(power_devig(mid), index=q.player_id.to_numpy())

    @staticmethod
    def blend(mkt: pd.Series, model: pd.Series, w: float, alive: pd.Series) -> pd.Series:
        idx = mkt.index
        b = np.exp((1 - w) * np.log(np.maximum(mkt.to_numpy(), 1e-9)) +
                   w * np.log(np.maximum(model.reindex(idx).fillna(1e-6).to_numpy(), 1e-9)))
        b = pd.Series(b, index=idx)
        return b / b.sum()

    # ------------------------------------------------------------------ trading
    def _book(self, key: str) -> Book:
        if key not in self.s.books:
            bank = self.s.winner_bankroll if key == "W" else self.s.bankroll
            self.s.books[key] = Book(bank)
        return self.s.books[key]

    def _decide(self, key: str, t, q: pd.DataFrame, p: pd.Series, names: dict, label: str):
        """H2 rules for one book: exits on flipped edge, then fractional Kelly entries."""
        book = self._book(key)
        q = q[q.player_id.isin(p.index)].copy()
        if q.empty:
            return
        q["p"] = q.player_id.map(p)
        bid, ask = q.bid.fillna(0).to_numpy(), q.ask.fillna(1).to_numpy()
        pv, mk = q.p.to_numpy(), q.ticker.to_numpy()
        pending = {(o.ticker, o.side, o.action) for o in self.s.orders if o.book == key}
        for i, m in enumerate(mk):
            nm = names.get(q.player_id.iloc[i], m)
            if book.yes.get(m, 0) > 0 and bid[i] > 0 and pv[i] < bid[i] - fee_pc(bid[i]) - EDGE \
                    and (m, "yes", "sell") not in pending:
                self._order(t, key, m, "yes", "sell", book.yes[m], bid[i], f"SELL {nm} YES {label} at {bid[i]*100:.1f}c")
            if book.no.get(m, 0) > 0 and ask[i] < 1 and (1 - pv[i]) < (1 - ask[i]) - fee_pc(1 - ask[i]) - EDGE \
                    and (m, "no", "sell") not in pending:
                self._order(t, key, m, "no", "sell", book.no[m], 1 - ask[i], f"SELL {nm} NO {label} at {(1-ask[i])*100:.1f}c")
        bank = book.bankroll
        # pending buys count as deployed and held (live orders can rest up to ORDER_TTL while the
        # engine decides every minute; without this the caps could be exceeded across legs)
        pend_buy = [o for o in self.s.orders if o.book == key and o.action == "buy"]
        pend_cost = sum(o.n * (o.price + fee_pc(o.price)) for o in pend_buy)
        kcash = KELLY * bank - book.cost - pend_cost
        room = MAX_DEPLOYED * bank - book.cost - pend_cost
        if kcash <= 0 or room <= 0:
            return
        py, pn = {}, {}
        for o in pend_buy:
            (py if o.side == "yes" else pn)[o.ticker] = (py if o.side == "yes" else pn).get(o.ticker, 0) + o.n
        hy = np.array([book.yes.get(m, 0) + py.get(m, 0) for m in mk], float)
        hn = np.array([book.no.get(m, 0) + pn.get(m, 0) for m in mk], float)
        dy, dn = kelly_targets(pv, ask, bid, hy, hn, kcash)
        cost = (dy * (ask + 0.07 * ask * (1 - ask))).sum() + (dn * ((1 - bid) + 0.07 * bid * (1 - bid))).sum()
        sc = min(1.0, room / cost) if cost > 0 else 0.0
        for i, m in enumerate(mk):
            nm = names.get(q.player_id.iloc[i], m)
            ny, nn = int(dy[i] * sc), int(dn[i] * sc)
            if ny > 0 and (m, "yes", "buy") not in pending:
                self._order(t, key, m, "yes", "buy", ny, ask[i],
                            f"BUY {nm} YES {label} at <= {ask[i]*100:.1f}c x {ny} (model {pv[i]*100:.1f}%)")
            if nn > 0 and (m, "no", "buy") not in pending:
                self._order(t, key, m, "no", "buy", nn, 1 - bid[i],
                            f"BUY {nm} NO {label} at <= {(1-bid[i])*100:.1f}c x {nn} (model {pv[i]*100:.1f}%)")

    def _order(self, t, key, ticker, side, action, n, price, label):
        o = Order(t, key, ticker, side, action, int(n), float(price), label)
        self.s.orders.append(o)
        self.s.alerts.append(dict(time=str(t), book=key, text=label, status="open"))

    def _fill_orders(self, t):
        keep, used = [], {}
        for o in self.s.orders:
            # orders on the same market draw on the same trades (as the backtest's volume budget)
            avail = self.feed.fillable(o.ticker, o.side, o.action, o.price, o.t, t) - used.get(o.ticker, 0)
            book = self.s.books.get(o.book)
            if avail > 0 and book is not None:
                n = min(o.n, avail)
                if o.action == "sell":
                    n = min(n, (book.yes if o.side == "yes" else book.no).get(o.ticker, 0))
                book.trade(t, o.ticker, o.side, o.action, n, o.price)
                used[o.ticker] = used.get(o.ticker, 0) + n
                self._mark(o, f"filled {n}")
            elif t - o.t >= ORDER_TTL:
                self._mark(o, "expired")
            else:
                keep.append(o)
        self.s.orders = keep

    def _mark(self, o, status):
        for a in reversed(self.s.alerts):
            if a["text"] == o.label and a["status"] == "open":
                a["status"] = status
                break

    def _settle(self, key: str, payouts: dict):
        book = self.s.books.get(key)
        if book is None or key in self.s.settled:
            return
        self.s.orders = [o for o in self.s.orders if o.book != key]
        start = book.bankroll
        book.settle(payouts)
        audit_book(book, start)
        pnl = book.cash - start
        if key == "W":
            self.s.winner_bankroll += pnl
            after = self.s.winner_bankroll
        else:
            self.s.bankroll += pnl
            after = self.s.bankroll
        self.s.settled[key] = dict(pnl=round(pnl, 2), R=pnl / start, bankroll_after=round(after, 2),
                                   fills=sum(1 for r in book.ledger if r[3] in ("buy", "sell")))

    def _round_payouts(self, f, r: int) -> dict | None:
        """Dead-heat payouts for round-r leader markets once every alive player finished it."""
        h = f.holes.assign(rel=f.holes.strokes - f.holes.par)
        cnt = h[h["round"] <= r].groupby("player_id").size()
        alive_ids = f.players[f.players.alive].player_id
        if not (cnt.reindex(alive_ids).fillna(0) >= 18 * r).all() and not f.final:
            return None
        tot = h[h["round"] <= r].groupby("player_id").rel.sum()[cnt >= 18 * r]
        if tot.empty:
            return None
        lead = set(tot[tot == tot.min()].index)
        # every market of this round ever seen (a held market may have no quote at this moment)
        tick = {m: pid for m, (pid, rr, kind) in self.markets.items() if kind == f"r{r}_lead"}
        return {m: (math.floor(100 / len(lead) + 1e-9) / 100 if pid in lead else 0.0)
                for m, pid in tick.items()}

    # ------------------------------------------------------------------ step
    def step(self, f) -> dict:
        t = f.time
        for m, pid, rr, kind in zip(f.quotes.ticker, f.quotes.player_id, f.quotes["round"], f.quotes.kind):
            self.markets[m] = (pid, rr, kind)
        if self.prev_t is not None:
            self._fill_orders(t)
        p = self.player_state(f)
        alive = p.set_index("player_id").alive
        names = dict(zip(p.player_id, p.name))
        win = self.winner_probs(p)
        target = self.target_round(p, f)
        # settle finished rounds
        for r in (1, 2, 3):
            key = f"R{r}"
            if key in self.s.books and key not in self.s.settled:
                pay = self._round_payouts(f, r)
                if pay is not None:
                    self._settle(key, pay)
        out_rl = None
        if target is not None:
            rl = self.round_leader_probs(p, f, target)
            q = f.quotes[f.quotes.kind == f"r{target}_lead"]
            m = self.market_probs(q, alive)
            if len(m):
                b = self.blend(m, rl, W_ROUND, alive)
                gap = float(rl[[i for i in rl.index if alive.get(i, False) and i not in m.index]].sum())
                model_ok = bool(rl[[i for i in rl.index if alive.get(i, False)]].notna().all())
                if (f"R{target}" not in self.s.settled and model_ok and gap <= MAX_UNMATCHED
                        and self._in_window(p, f, target)):
                    self._decide(f"R{target}", t, q, b, names, f"R{target} leader")
                out_rl = pd.DataFrame(dict(model=rl, market=m, blend=b))
            else:
                out_rl = pd.DataFrame(dict(model=rl))
        qw = f.quotes[f.quotes.kind == "winner"]
        mw = self.market_probs(qw, alive)
        bw = self.blend(mw, win["win"], W_WIN, alive) if len(mw) else pd.Series(dtype=float)
        gap_w = float(win["win"][[i for i in win.index if alive.get(i, False) and i not in mw.index]].sum())
        if len(mw) and not f.final and gap_w <= MAX_UNMATCHED:
            self._decide("W", t, qw, bw, names, "to win")
        if f.final and "W" in self.s.books and hasattr(self.feed, "results"):
            # settle only once Kalshi has posted a winner (live, results can lag ESPN's "final")
            res = self.feed.results()
            winner_mk = [m for m, (pid, rr, kind) in self.markets.items() if kind == "winner"]
            if any(res.get(m, 0.0) > 0 for m in winner_mk):
                self._settle("W", {m: res.get(m, 0.0) for m in winner_mk})
        self.prev_t = t
        return self.render(f, p, win, mw, bw, target, out_rl)

    # ------------------------------------------------------------------ output
    def render(self, f, p, win, mw, bw, target, rl) -> dict:
        p = p.set_index("player_id")
        rows = []
        for pid, r in p.iterrows():
            row = dict(id=str(pid), name=r["name"], alive=bool(r.alive), to_par=int(r.to_par),
                       holes=int(r.holes), thru=int(r.rnd_holes), today=int(r.rnd_to_par), round=int(r["round"]),
                       skill=round(float(r.skill), 2),
                       win=round(float(win["win"].get(pid, 0)), 4),
                       top10=round(float(win["top10"].get(pid, 0)), 4),
                       make_cut=round(float(win["make_cut"].get(pid, 0)), 4),
                       win_mkt=_r(mw.get(pid)), win_blend=_r(bw.get(pid)))
            if rl is not None:
                for c in rl.columns:
                    row[f"rl_{c}"] = _r(rl[c].get(pid))
            rows.append(row)
        rows.sort(key=lambda x: (not x["alive"], x["to_par"], -x["holes"]))
        top = sorted(rows, key=lambda x: -(x["win_blend"] or x["win"]))[:12]
        self.s.history.append(dict(time=str(f.time), win={x["id"]: x["win_blend"] or x["win"] for x in top},
                                   rl={x["id"]: x.get("rl_blend") or x.get("rl_model") for x in rows
                                       if (x.get("rl_blend") or x.get("rl_model") or 0) > 0.03}))
        books = {}
        for k, b in self.s.books.items():
            books[k] = dict(start=round(b.bankroll, 2), cash=round(b.cash, 2), cost=round(b.cost, 2),
                            yes={m: n for m, n in b.yes.items() if n}, no={m: n for m, n in b.no.items() if n},
                            settled=self.s.settled.get(k))
        return dict(time=str(f.time), event=dict(id=self.ev.event_id, name=self.ev.name, season=self.ev.season,
                                                  rounds=self.ev.n_rounds),
                    target_round=target, final=f.final, players=rows,
                    bankroll=round(self.s.bankroll, 2), winner_bankroll=round(self.s.winner_bankroll, 2),
                    books=books, alerts=self.s.alerts[-60:], settled=self.s.settled,
                    tickers=dict(zip(f.quotes.ticker, f.quotes.player_id.astype(str))),
                    names={str(k): v for k, v in zip(p.index, p["name"])})


def _r(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 4)

"""Live / replay engine: frame -> model probabilities, market probabilities, blend, paper trades.

Paper trading follows the pre-registered H2 rules (docs/PREREGISTRATION.md) on round-leader
markets: once an hour from 1 h before the round's first tee time (the backtests' schedule, see
DECIDE_EVERY), for the round being played, edge >= 1c after fees,
0.25 multi-outcome Kelly, at most 50 % of the bankroll deployed, limit orders at the current quote
that fill only if the market trades through them afterwards (feed.fillable), Kalshi taker fees,
exits when the edge flips. The bankroll compounds only when a round settles: each round's book
is sized off the bankroll after the previous round paid out. A round book settles when Kalshi
settled that round's markets, at Kalshi's settlement values (feed.round_settlement); only when
the feed has no Kalshi settlement does the engine settle from ESPN scores (_round_payouts).
Winner markets get a separate shadow book with the H3 rules (that test failed; it is shown for
information only).

Account mode (season replay, scripts/build_season.py; opt-in, default off): several engines share
one Account. Round books are sized off the account's bankroll, and MAX_DEPLOYED caps the cost of
every unsettled round book of every event plus pending buy orders, not one book at a time.
"""
from __future__ import annotations

import math
import pickle
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.markets.audit import power_devig
from pgasim.markets.backtest import EDGE, KELLY, MAX_DEPLOYED, Book, contracts, fee_pc, kelly_targets, side_pnl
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
# Decision schedule of the backtests (H2 / H3): one decision per book per hour. Round leaders only
# from 1 h before the round's first tee time to 11 h after it (scripts/eval_round_leader.py);
# winner markets only while play is on, i.e. a hole was completed in the last hour
# (pgasim/data/snapshots.py). Deciding every frame instead re-ran the Kelly sizing on simulation
# noise each minute and churned fees (amendment in docs/PREREGISTRATION.md, H2b).
DECIDE_EVERY = pd.Timedelta(hours=1)
RL_OPEN, RL_CLOSE = pd.Timedelta(hours=1), pd.Timedelta(hours=11)
# A feed whose Kalshi settlement can still arrive (live recordings: `kalshi_pending`) settles a
# round from ESPN scores only this long after ESPN first showed the round complete. 2026: Kalshi
# settled all 117 round-leader rounds within 6.7 h of the T1-estimated round end (scripts.check_timing).
SETTLE_WAIT = pd.Timedelta(hours=12)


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


class Account:
    """One bankroll shared by the round-leader books of several engines (season replay).

    bank changes only when a book settles. open_cost: cost of every unsettled round book of every
    registered engine (incl. fees) plus the notional of their pending buy orders (incl. the
    per-contract fee estimate). The winner shadow books are not part of the account."""

    def __init__(self, bank: float = 1000.0):
        self.bank = float(bank)
        self.engines: list = []

    def open_books(self):
        for e in self.engines:
            for k, b in e.s.books.items():
                if k != "W" and k not in e.s.settled:
                    yield b

    def pending(self) -> float:
        return sum(o.n * (o.price + fee_pc(o.price)) for e in self.engines for o in e.s.orders
                   if o.book != "W" and o.action == "buy")

    def open_cost(self, pending: bool = True) -> float:
        return sum(b.cost for b in self.open_books()) + (self.pending() if pending else 0.0)

    def room(self) -> float:
        return MAX_DEPLOYED * self.bank - self.open_cost()


def _buys(book: Book) -> int:
    return sum(1 for r in book.ledger if r[3] == "buy")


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
                 seed: int = 0, sides: str = "both", account: Account | None = None):
        """ratings: player_id -> pre (strokes gained per round), pre_w (effective rounds).
        sides: 'both' (H2 rules) or 'yes' / 'no' to buy one side only (H4 replay, PREREGISTRATION).
        account: shared Account (season replay); None = this engine's own bankroll (default)."""
        self.feed = feed
        self.ev = feed.event
        self.rat = ratings
        self.sp = SkillParams()
        self.tables = pickle.load(open(P / "hole_tables.pkl", "rb"))
        self.n_sims = n_sims
        self.sides = sides
        self.rng = np.random.default_rng(seed)
        self.account = account
        if account is not None:
            account.engines.append(self)
            bankroll_rl = account.bank
        else:
            bankroll_rl = bankroll
        self.s = EngineState(bankroll=bankroll_rl, winner_bankroll=bankroll)
        self.t = None                      # time of the frame being processed
        self.prev_t = None
        self.markets: dict = {}            # ticker -> (player_id, round) for every market seen
        self.last_decision: dict = {}      # book -> time of its last decision
        self.n_holes = 0
        self.last_play = None              # last frame at which a hole was completed
        self.espn_done: dict = {}          # round -> first frame at which ESPN showed it complete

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
        """Power de-vig of usable mids over alive players. Same quote rule as
        pgasim.markets.audit.quote_grid: no ask (>= $1 or missing) with a bid >= 50c counts as
        mid (bid + 1) / 2 (a near-certain leader nobody offers); no ask with a lower bid, no bid,
        and placeholders (no bid, ask above 5c) are dropped."""
        q = q[q.player_id.map(alive).fillna(False).astype(bool)]
        noask = q.ask.isna() | (q.ask >= 1)
        fav = noask & (q.bid >= 0.5)
        ask = q.ask.mask(fav, 1.0)
        ok = ~(noask & ~fav) & ~((q.bid <= 0) & (ask > 0.05)) & q.bid.notna()
        q, ask = q[ok], ask[ok]
        if len(q) < 5:
            return pd.Series(dtype=float)
        mid = ((q.bid + ask) / 2).to_numpy()
        return pd.Series(power_devig(mid), index=q.player_id.to_numpy())

    @staticmethod
    def blend(mkt: pd.Series, model: pd.Series, w: float, alive: pd.Series) -> pd.Series:
        """market^(1-w) x model^w over the quoted players, scaled to 1 - U, where U is the model
        probability of alive players without a usable quote (H2c: their mass is kept, not spread
        over the quoted players; kelly_targets treats 1 - sum as "none of these")."""
        idx = mkt.index
        b = np.exp((1 - w) * np.log(np.maximum(mkt.to_numpy(), 1e-9)) +
                   w * np.log(np.maximum(model.reindex(idx).fillna(1e-6).to_numpy(), 1e-9)))
        b = pd.Series(b, index=idx)
        out = model[[i for i in model.index if bool(alive.get(i, False)) and i not in idx]]
        u = float(np.clip(np.nansum(out.to_numpy(float)), 0.0, 1.0))
        return b / b.sum() * (1 - u)

    # ------------------------------------------------------------------ trading
    def _bank(self, key: str) -> float:
        """Bankroll that sizes book `key` now: the account's in account mode, else the book's own."""
        if key != "W" and self.account is not None:
            return self.account.bank
        return self._book(key).bankroll

    def _book(self, key: str) -> Book:
        if key not in self.s.books:
            if key == "W":
                bank = self.s.winner_bankroll
            else:
                bank = self.account.bank if self.account is not None else self.s.bankroll
            self.s.books[key] = Book(bank)
        return self.s.books[key]

    def _open_round_cost(self, pending: bool = True) -> float:
        """Cost of this engine's unsettled round books, plus (pending=True) the notional of their
        pending buy orders incl. the per-contract fee estimate (the per-event MAX_DEPLOYED base)."""
        c = sum(b.cost for k, b in self.s.books.items() if k != "W" and k not in self.s.settled)
        if pending:
            c += sum(o.n * (o.price + fee_pc(o.price)) for o in self.s.orders
                     if o.book != "W" and o.action == "buy")
        return c

    def _room(self, key: str, bank: float, book: Book) -> float:
        """Cash book `key` may still deploy under MAX_DEPLOYED: the winner book on its own; round
        books over all open round books of all events (account mode) or of this event, plus
        their pending buy orders."""
        if key == "W":
            return MAX_DEPLOYED * bank - book.cost
        if self.account is not None:
            return self.account.room()
        return MAX_DEPLOYED * self.s.bankroll - self._open_round_cost()

    def _due(self, key: str, t) -> bool:
        last = self.last_decision.get(key)
        return last is None or t - last >= DECIDE_EVERY

    def _rl_window(self, f, target: int) -> bool:
        tee = f.rounds.loc[f.rounds["round"] == target, "tee_time"].dropna()
        if tee.empty:
            return False
        first = pd.Timestamp(tee.min())
        return first - RL_OPEN <= f.time <= first + RL_CLOSE

    def _decide(self, key: str, t, q: pd.DataFrame, p: pd.Series, names: dict, label: str):
        """H2 rules for one book: exits on flipped edge, then fractional Kelly entries."""
        self.last_decision[key] = t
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
        bank = self._bank(key)
        kcash = KELLY * bank - book.cost
        room = self._room(key, bank, book)
        if kcash <= 0 or room <= 0:
            return
        hy = np.array([book.yes.get(m, 0) for m in mk], float)
        hn = np.array([book.no.get(m, 0) for m in mk], float)
        dy, dn = kelly_targets(pv, ask, bid, hy, hn, kcash, self.sides)
        cost = (dy * (ask + 0.07 * ask * (1 - ask))).sum() + (dn * ((1 - bid) + 0.07 * bid * (1 - bid))).sum()
        sc = min(1.0, room / cost) if cost > 0 else 0.0
        for i, m in enumerate(mk):
            nm = names.get(q.player_id.iloc[i], m)
            ny, nn = contracts(dy[i] * sc), contracts(dn[i] * sc)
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
        keep = []
        for o in self.s.orders:
            avail = self.feed.fillable(o.ticker, o.side, o.action, o.price, o.t, t)
            book = self.s.books.get(o.book)
            if avail > 0 and book is not None:
                n = min(o.n, avail)
                if o.action == "sell":
                    n = min(n, (book.yes if o.side == "yes" else book.no).get(o.ticker, 0))
                book.trade(t, o.ticker, o.side, o.action, n, o.price)
                self._mark(o, f"filled {n}")
            elif t - o.t >= ORDER_TTL:
                self._mark(o, "expired")
            else:
                keep.append(o)
        self.s.orders = keep
        self._check_exposure()

    def _check_exposure(self):
        """MAX_DEPLOYED holds over all open round books of this event (default) or of the account
        (account mode), and for the winner shadow book on its own; slack of 1 cent per buy fill
        for Kalshi's per-order fee rounding."""
        tol = 1e-6
        if self.account is not None:
            acc = self.account
            n = sum(_buys(b) for b in acc.open_books())
            cost = acc.open_cost(pending=False)
            assert cost <= MAX_DEPLOYED * acc.bank + 0.01 * n + tol, \
                f"account exposure {cost:.2f} > {MAX_DEPLOYED} x {acc.bank:.2f}"
        else:
            n = sum(_buys(b) for k, b in self.s.books.items() if k != "W" and k not in self.s.settled)
            cost = self._open_round_cost(pending=False)
            assert cost <= MAX_DEPLOYED * self.s.bankroll + 0.01 * n + tol, \
                f"round books exposure {cost:.2f} > {MAX_DEPLOYED} x {self.s.bankroll:.2f}"
        for k, b in self.s.books.items():
            if k in self.s.settled or k != "W":
                continue
            assert b.cost <= MAX_DEPLOYED * b.bankroll + 0.01 * _buys(b) + tol, \
                f"book {k} exposure {b.cost:.2f} > {MAX_DEPLOYED} x {b.bankroll:.2f}"

    def _mark(self, o, status):
        for a in reversed(self.s.alerts):
            if a["text"] == o.label and a["status"] == "open":
                a["status"] = status
                break

    def _settle(self, key: str, payouts: dict, source: str = "espn"):
        """Pay out book `key` (payouts: market -> value of one YES contract). R = P&L / the book's
        starting bankroll; in account mode also R_acc = P&L / the account bankroll just before
        this P&L is added (so the account multiple is the product of 1 + R_acc)."""
        book = self.s.books.get(key)
        if book is None or key in self.s.settled:
            return
        self._check_exposure()
        self.s.orders = [o for o in self.s.orders if o.book != key]
        start = book.bankroll
        book.settle(payouts)
        total = start + sum(r[-1] for r in book.ledger)
        assert abs(total - book.cash) < 1e-6, "ledger does not reconcile"
        pnl = book.cash - start
        side = side_pnl(book.ledger)         # a netted YES + NO pair: half to each side
        extra = {}
        if key == "W":
            self.s.winner_bankroll += pnl
            after = self.s.winner_bankroll
        elif self.account is not None:
            extra["R_acc"] = pnl / self.account.bank if self.account.bank else 0.0
            self.account.bank += pnl
            self.s.bankroll = after = self.account.bank
        else:
            self.s.bankroll += pnl
            after = self.s.bankroll
        self.s.settled[key] = dict(pnl=round(pnl, 2), R=pnl / start, bankroll_after=round(after, 2),
                                   fills=sum(1 for r in book.ledger if r[3] in ("buy", "sell")),
                                   t=None if self.t is None else str(self.t), source=source,
                                   start=round(start, 2), yes_pnl=round(side["yes"], 4),
                                   no_pnl=round(side["no"], 4), pnl_exact=pnl, **extra)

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
        tick = {m: pid for m, (pid, rr) in self.markets.items() if pd.notna(rr) and int(rr) == r}
        return {m: (math.floor(100 / len(lead) + 1e-9) / 100 if pid in lead else 0.0)
                for m, pid in tick.items()}

    # ------------------------------------------------------------------ step
    def step(self, f) -> dict:
        t = self.t = f.time
        for m, pid, rr in zip(f.quotes.ticker, f.quotes.player_id, f.quotes["round"]):
            self.markets[m] = (pid, rr)
        if self.prev_t is not None:
            self._fill_orders(t)
        if len(f.holes) > self.n_holes:
            self.n_holes, self.last_play = len(f.holes), t
        p = self.player_state(f)
        alive = p.set_index("player_id").alive
        names = dict(zip(p.player_id, p.name))
        win = self.winner_probs(p)
        target = self.target_round(p, f)
        # settle finished rounds: when Kalshi settled them, at Kalshi's values; from ESPN scores
        # only if the feed has no Kalshi settlement for the round, and for a feed whose Kalshi
        # settlement may still arrive (live) only SETTLE_WAIT after ESPN showed the round complete
        for r in (1, 2, 3):
            key = f"R{r}"
            if key in self.s.books and key not in self.s.settled:
                ks = self.feed.round_settlement(r, t) if hasattr(self.feed, "round_settlement") else None
                if ks is not None:
                    ts, pay = ks
                    if ts <= t:
                        self._settle(key, pay, "kalshi")
                    continue
                pay = self._round_payouts(f, r)
                if pay is None:
                    continue
                first = self.espn_done.setdefault(r, t)
                if not getattr(self.feed, "kalshi_pending", False):
                    self._settle(key, pay)
                elif t - first >= SETTLE_WAIT:
                    self._settle(key, pay, "espn-timeout")
        out_rl = None
        if target is not None:
            rl = self.round_leader_probs(p, f, target)
            q = f.quotes[f.quotes.kind == f"r{target}_lead"]
            m = self.market_probs(q, alive)
            if len(m):
                b = self.blend(m, rl, W_ROUND, alive)
                gap = float(rl[[i for i in rl.index if alive.get(i, False) and i not in m.index]].sum())
                if f"R{target}" not in self.s.settled and gap <= MAX_UNMATCHED \
                        and self._due(f"R{target}", t) and self._rl_window(f, target):
                    self._decide(f"R{target}", t, q, b, names, f"R{target} leader")
                out_rl = pd.DataFrame(dict(model=rl, market=m, blend=b))
            else:
                out_rl = pd.DataFrame(dict(model=rl))
        qw = f.quotes[f.quotes.kind == "winner"]
        mw = self.market_probs(qw, alive)
        bw = self.blend(mw, win["win"], W_WIN, alive) if len(mw) else pd.Series(dtype=float)
        gap_w = float(win["win"][[i for i in win.index if alive.get(i, False) and i not in mw.index]].sum())
        in_play = self.last_play is not None and t - self.last_play <= pd.Timedelta(hours=1)
        if len(mw) and not f.final and gap_w <= MAX_UNMATCHED and in_play and self._due("W", t):
            self._decide("W", t, qw, bw, names, "to win")
        if f.final and "W" in self.s.books and hasattr(self.feed, "results"):
            # settle only once Kalshi has posted a winner (live, results can lag ESPN's "final")
            res = self.feed.results()
            winner_mk = [m for m, (pid, rr) in self.markets.items() if pd.isna(rr)]   # round None / NaN
            if any(res.get(m, 0.0) > 0 for m in winner_mk):
                self._settle("W", {m: res.get(m, 0.0) for m in winner_mk}, "kalshi")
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
        # Display only (nothing below feeds a decision): for each open position, the average price
        # paid, and per frame the market's YES mid and the blend for that market.
        by_id = {x["id"]: x for x in rows}
        quote = {m: (bid, ask, str(pid)) for m, bid, ask, pid in
                 zip(f.quotes.ticker, f.quotes.bid, f.quotes.ask, f.quotes.player_id)}
        books, pos = {}, {}
        for k, b in self.s.books.items():
            entry = {"yes": {}, "no": {}}
            for side, held in (("yes", b.yes), ("no", b.no)):
                for m, n in held.items():
                    if not n:
                        continue
                    buys = [(e[4], e[5]) for e in b.ledger if e[1] == m and e[2] == side and e[3] == "buy"]
                    if buys:
                        entry[side][m] = round(sum(c * px for c, px in buys) / sum(c for c, _ in buys), 4)
                    bid, ask, pid = quote.get(m, (None, None, None))
                    mid = (bid + ask) / 2 if bid is not None and ask is not None and np.isfinite(bid + ask) else None
                    x = by_id.get(pid, {})
                    blend = x.get("win_blend") if k == "W" else (x.get("rl_blend") if k == f"R{target}" else None)
                    pos[m] = [_r(mid), blend]
            books[k] = dict(start=round(b.bankroll, 2), cash=round(b.cash, 2), cost=round(b.cost, 2),
                            yes={m: n for m, n in b.yes.items() if n}, no={m: n for m, n in b.no.items() if n},
                            entry=entry, settled=self.s.settled.get(k))
        self.s.history.append(dict(time=str(f.time), win={x["id"]: x["win_blend"] or x["win"] for x in top},
                                   rl={x["id"]: x.get("rl_blend") or x.get("rl_model") for x in rows
                                       if (x.get("rl_blend") or x.get("rl_model") or 0) > 0.03},
                                   pos=pos))
        return dict(time=str(f.time), event=dict(id=self.ev.event_id, name=self.ev.name, season=self.ev.season,
                                                  rounds=self.ev.n_rounds),
                    target_round=target, final=f.final, players=rows,
                    bankroll=round(self.s.bankroll, 2), winner_bankroll=round(self.s.winner_bankroll, 2),
                    books=books, alerts=self.s.alerts[-60:], settled=self.s.settled,
                    tickers=dict(zip(f.quotes.ticker, f.quotes.player_id.astype(str))),
                    names={str(k): v for k, v in zip(p.index, p["name"])})


def _r(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), 4)

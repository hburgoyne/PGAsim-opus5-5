"""Backtester for mutually exclusive Kalshi markets (one winner, dead-heat payouts), following the
pre-registered H2 rules (docs/PREREGISTRATION.md).

* Decisions at snapshot t use only quotes from candles closing at or before t.
* Each order is a limit at that quote; it fills only if the next hour's candle trades through it
  (ask low <= limit for buys, bid high >= limit for sells), at the limit, for at most
  FILL_SHARE of that market's volume in that hour.
* Kalshi quadratic taker fee 0.07 x C x P x (1 - P), rounded up to the cent per order.
* Sizing: fractional multi-outcome Kelly over "which player leads", counting holdings.
* Every cash movement goes through a ledger; final bankroll = ledger sum (reconciled).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import minimize

EDGE = 0.01           # required edge after fees, per contract
KELLY = 0.25          # fraction of Kelly
MAX_DEPLOYED = 0.50   # max total cost of open positions / bankroll
FILL_SHARE = 0.25     # max share of the next hour's volume we can fill


def fee(price: float, n: int) -> float:
    """Kalshi quadratic taker fee for one order of n contracts at price (dollars)."""
    if n <= 0:
        return 0.0
    return math.ceil(round(0.07 * n * price * (1 - price) * 100, 6)) / 100


def fee_pc(price: float) -> float:
    """Approximate per-contract fee for decision purposes (no rounding)."""
    return 0.07 * price * (1 - price)


@dataclass
class Book:
    bankroll: float
    cash: float = 0.0
    yes: dict = field(default_factory=dict)      # market -> contracts
    no: dict = field(default_factory=dict)
    cost: float = 0.0                             # cost of open positions (incl. fees)
    ledger: list = field(default_factory=list)    # (time, market, side, action, n, price, fee, cash)

    def __post_init__(self):
        self.cash = self.bankroll

    def trade(self, t, m, side, action, n, price):
        if n <= 0:
            return
        f = fee(price, n)
        sign = -1 if action == "buy" else 1
        amount = sign * n * price - f
        self.cash += amount
        pos = self.yes if side == "yes" else self.no
        pos[m] = pos.get(m, 0) + (n if action == "buy" else -n)
        if action == "buy":
            self.cost += n * price + f
        else:
            self.cost = max(0.0, self.cost - n * price)
        self.ledger.append((t, m, side, action, n, price, f, amount))

    def settle(self, payout_yes: dict):
        """payout_yes: market -> payout per YES contract (0, 1, or 1/N rounded down)."""
        for m, n in self.yes.items():
            if n:
                v = n * payout_yes.get(m, 0.0)
                self.cash += v
                self.ledger.append((None, m, "yes", "settle", n, payout_yes.get(m, 0.0), 0.0, v))
        for m, n in self.no.items():
            if n:
                v = n * (1 - payout_yes.get(m, 0.0))
                self.cash += v
                self.ledger.append((None, m, "no", "settle", n, 1 - payout_yes.get(m, 0.0), 0.0, v))
        self.yes, self.no = {}, {}


def audit_book(book: Book, start: float) -> None:
    """Independent check of a settled book (not the ledger summed against itself): recompute
    every cash movement from (n, price) with fee(), check that cash never went negative, that
    every position was closed or settled, and that sells never exceeded holdings."""
    cash, pos = start, {}
    for t, m, side, action, n, price, f, amount in book.ledger:
        if action == "settle":
            v = n * price
            pos[(m, side)] = pos.get((m, side), 0) - n
        else:
            assert abs(f - fee(price, n)) < 1e-9, "fee mismatch"
            v = (n * price if action == "sell" else -n * price) - f
            pos[(m, side)] = pos.get((m, side), 0) + (n if action == "buy" else -n)
            assert pos[(m, side)] >= 0, "sold more than held"
        assert abs(v - amount) < 1e-9, "cash movement mismatch"
        cash += v
        assert cash >= -1e-6, "cash went negative"
    assert abs(cash - book.cash) < 1e-6, "ledger does not reconcile"
    assert all(v == 0 for v in pos.values()), "position left open after settlement"


def kelly_targets(p: np.ndarray, ask: np.ndarray, bid: np.ndarray, held_yes: np.ndarray,
                  held_no: np.ndarray, kelly_cash: float) -> tuple[np.ndarray, np.ndarray]:
    """Additional YES / NO contracts maximising sum_j p_j log(W_j) over outcomes j = 'market j
    wins' plus 'none of these', with W the Kelly sub-bankroll's wealth in each outcome.
    Only legs passing the edge test may be bought."""
    n = len(p)
    cy = ask + np.array([fee_pc(a) for a in ask])
    cn = (1 - bid) + np.array([fee_pc(1 - b) for b in bid])
    ok_y = (p - cy >= EDGE) & (ask < 1)
    ok_n = ((1 - p) - cn >= EDGE) & (bid > 0)
    iy, inn = np.flatnonzero(ok_y), np.flatnonzero(ok_n)
    if len(iy) + len(inn) == 0 or kelly_cash <= 0:
        return np.zeros(n), np.zeros(n)
    # solve in units of the Kelly sub-bankroll (the optimiser is not scale invariant)
    sc = kelly_cash
    held_yes, held_no, kelly_cash = held_yes / sc, held_no / sc, 1.0
    p_other = max(0.0, 1 - p.sum())
    probs = np.append(p, p_other)

    def wealth(x):
        dy, dn = np.zeros(n), np.zeros(n)
        dy[iy], dn[inn] = x[:len(iy)], x[len(iy):]
        cash = kelly_cash - (dy * cy).sum() - (dn * cn).sum()
        yes_tot, no_tot = held_yes + dy, held_no + dn
        w = cash + no_tot.sum() - np.append(no_tot, 0) + np.append(yes_tot, 0)
        return w

    def obj(x):
        w = wealth(x)
        if (w <= 1e-9).any():
            return 1e9
        return -(probs * np.log(w)).sum()
    x0 = np.zeros(len(iy) + len(inn))
    res = minimize(obj, x0, method="L-BFGS-B", bounds=[(0, None)] * len(x0))
    dy, dn = np.zeros(n), np.zeros(n)
    dy[iy], dn[inn] = res.x[:len(iy)], res.x[len(iy):]
    return dy * sc, dn * sc

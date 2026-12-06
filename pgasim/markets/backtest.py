"""Backtester for mutually exclusive Kalshi markets (one winner, dead-heat payouts), following the
pre-registered H2 rules (docs/PREREGISTRATION.md).

* Decisions at snapshot t use only quotes from candles closing at or before t, and only markets
  with more than MIN_VOLUME contracts traded at or before t (H2c).
* Each order is a limit at that quote. Fill rule (H2c, `fill_ok` / `fill_cap`, shared by the
  backtests and `HistoricalFeed.fillable`): the fill candle is the first candle starting at or
  after t (ending in [t + 1 h, t + 2 h)); in YES terms (limit L = price for YES orders, 1 - price for NO orders) a YES buy /
  NO sell fills only if that candle has volume and its lowest *traded* price is <= L, a YES sell /
  NO buy only if its highest traded price is >= L; at the limit; for at most
  FILL_SHARE x min(volume of the candle ending in (t - 1 h, t], volume of the fill candle).
* Kalshi quadratic taker fee 0.07 x C x P x (1 - P), rounded up to the cent per order.
* Sizing: fractional multi-outcome Kelly over "which player leads", counting holdings, solved by a
  deterministic log-barrier Newton method; orders are whole contracts (`contracts`).
* YES and NO held on the same market are netted (Kalshi pays $1 per pair at once).
* Every cash movement goes through a ledger; final bankroll = ledger sum (reconciled).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

EDGE = 0.01           # required edge after fees, per contract
KELLY = 0.25          # fraction of Kelly
MAX_DEPLOYED = 0.50   # max total cost of open positions / bankroll
FILL_SHARE = 0.25     # max share of min(last known hour's volume, fill hour's volume) we can fill
MIN_VOLUME = 100.0    # a market is tradable / de-vigged at t only once > 100 contracts traded by t

# Sensitivities of the fill rule (H2c; reported, not pass criteria). The defaults are the rule.
#   FILL_RULE "through": a trade at or through the limit; "strict": strictly through it.
#   SLIPPAGE: dollars added to every buy price and taken off every sell price at the fill.
FILL_RULE = "through"
SLIPPAGE = 0.0


def _num(r, k) -> float:
    v = r.get(k) if hasattr(r, "get") else getattr(r, k, None)
    try:
        v = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return v


def fill_ok(side: str, action: str, price: float, cand, rule: str | None = None) -> bool:
    """Would a limit order (side 'yes'/'no', action 'buy'/'sell', at `price` for that side) have
    filled in candle `cand` (a row with price_low, price_high, volume)? Missing data -> False."""
    if cand is None:
        return False
    rule = rule or FILL_RULE
    vol = _num(cand, "volume")
    if not (vol > 0):
        return False
    lim = price if side == "yes" else 1 - price
    if (side == "yes") == (action == "buy"):      # needs someone selling YES at <= lim
        px = _num(cand, "price_low")
        return bool(px < lim - 1e-9) if rule == "strict" else bool(px <= lim + 1e-9)
    px = _num(cand, "price_high")                 # needs someone buying YES at >= lim
    return bool(px > lim + 1e-9) if rule == "strict" else bool(px >= lim - 1e-9)


def fill_cap(v_prev, v_fill) -> int:
    """Most contracts one order can fill: FILL_SHARE of the smaller of the last known hour's volume
    (candle ending in (t - 1 h, t]; 0 if there is none) and the fill hour's volume."""
    v = [float(x) if x is not None and np.isfinite(float(x)) else 0.0 for x in (v_prev, v_fill)]
    return int(math.floor(FILL_SHARE * max(0.0, min(v))))


def fill_candles(cand: pd.DataFrame | None, t0, t1=None):
    """(previous candle, fill candle) for an order placed at t0, from one market's candles sorted
    by `time` (the END of each candle's hour). Previous: the last candle ending in (t0 - 1 h, t0].
    Fill: the first candle that STARTS at or after t0, i.e. ends in [t0 + 1 h, t0 + 2 h), and not
    after t1 (for an order on the hour, the candle ending at t0 + 1 h; for one at 13:30, the
    candle ending 15:00, never the one ending 14:00, which began before the order). None where
    there is none."""
    if cand is None or len(cand) == 0:
        return None, None
    hr = pd.Timedelta(hours=1)
    times = cand["time"]
    i = int(times.searchsorted(t0 + hr, side="left"))      # first candle ending at or after t0 + 1 h
    ok = i < len(cand) and times.iloc[i] < t0 + 2 * hr and (t1 is None or times.iloc[i] <= t1)
    fill = cand.iloc[i] if ok else None
    j = int(times.searchsorted(t0, side="right")) - 1       # last candle ending at or before t0
    prev = cand.iloc[j] if j >= 0 and times.iloc[j] > t0 - hr else None
    return prev, fill


def fillable(side: str, action: str, price: float, cand: pd.DataFrame | None, t0, t1=None,
             rule: str | None = None) -> int:
    """Contracts an order placed at t0 could fill (0 if the fill rule fails). The single
    implementation used by the backtests and HistoricalFeed.fillable."""
    prev, nxt = fill_candles(cand, t0, t1)
    if not fill_ok(side, action, price, nxt, rule):
        return 0
    return fill_cap(None if prev is None else _num(prev, "volume"), _num(nxt, "volume"))


def fill_price(action: str, price: float, slip: float | None = None) -> float:
    """Price paid / received at the fill: the limit, worsened by SLIPPAGE (sensitivity only)."""
    slip = SLIPPAGE if slip is None else slip
    if not slip:
        return price
    return min(0.99, price + slip) if action == "buy" else max(0.01, price - slip)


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
    """One book's positions and cash. `cost` is the book's net cash outlay while open: buys and
    their fees add, sales subtract the proceeds net of their fee, and a redeemed YES/NO pair
    subtracts the $1 it pays (the pair's loss beyond $1 stays counted, it is spent), floored at
    0. Without the floor, cost = bankroll - cash. MAX_DEPLOYED and the Kelly cash are measured on it."""
    bankroll: float
    cash: float = 0.0
    yes: dict = field(default_factory=dict)      # market -> contracts
    no: dict = field(default_factory=dict)
    cost: float = 0.0                             # net cash outlay of open positions (incl. fees)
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
            self.cost = max(0.0, self.cost - (n * price - f))     # proceeds net of the sell fee
        self.ledger.append((t, m, side, action, n, price, f, amount))
        if action == "buy":
            # Kalshi nets YES against NO on the same market: each pair is redeemed for $1 at once
            k = min(self.yes.get(m, 0), self.no.get(m, 0))
            if k > 0:
                self.yes[m] -= k
                self.no[m] -= k
                self.cash += k
                self.cost = max(0.0, self.cost - k)
                self.ledger.append((t, m, "pair", "redeem", k, 1.0, 0.0, float(k)))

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


def side_pnl(ledger) -> dict:
    """Cash of a book's ledger by side: {"yes", "no", "pair"}; "pair" is the $1 per redeemed YES +
    NO pair (KNOWN_ISSUES #30), and "yes" / "no" each include half of it, so yes + no = the total
    (the attribution of Engine._settle and scripts.explore_side_split)."""
    out = {"yes": 0.0, "no": 0.0, "pair": 0.0}
    for r in ledger:
        out[r[2]] += r[-1]
    out["yes"] += out["pair"] / 2
    out["no"] += out["pair"] / 2
    return out


def contracts(x: float) -> int:
    """Whole contracts to order for a Kelly size x: x rounded down, with 1e-6 tolerance so that a
    size the solver returns as 4.9999999 is 5 on every machine (I12)."""
    return int(x + 1e-6) if x > 0 else 0


BARRIERS = 10.0 ** -np.arange(3, 15)   # log-barrier weights 1e-3 .. 1e-14 (fixed schedule)
NEWTON_STEPS = 60                      # at most per barrier weight
MIN_LEG = 1e-3                         # legs below 0.001 contract are barrier residue -> 0


def _kelly_newton(A: np.ndarray, w0: np.ndarray, probs: np.ndarray) -> np.ndarray:
    """max_x sum_j probs_j log(w0_j + (A x)_j) subject to x >= 0, by a log-barrier Newton method
    with a fixed barrier schedule, analytic gradient / Hessian and backtracking. Pure numpy and
    deterministic (no optimiser tolerances that differ across scipy builds)."""
    m = A.shape[1]
    x = np.full(m, 1e-4)
    while (w0 + A @ x <= 0).any():
        x *= 0.5
    for mu in BARRIERS:
        for _ in range(NEWTON_STEPS):
            w = w0 + A @ x
            g = A.T @ (probs / w) + mu / x
            H = (A * (probs / w ** 2)[:, None]).T @ A + np.diag(mu / x ** 2)   # minus the Hessian
            d = np.linalg.solve(H, g)                                          # ascent direction
            dec = g @ d
            if not dec > 1e-16:
                break
            s = 1.0
            neg = d < 0
            if neg.any():
                s = min(s, 0.99 * (-x[neg] / d[neg]).min())
            wd = A @ d
            neg = wd < 0
            if neg.any():
                s = min(s, 0.99 * (-w[neg] / wd[neg]).min())
            f0 = (probs * np.log(w)).sum() + mu * np.log(x).sum()
            accepted = False
            while s > 1e-16:
                xn = x + s * d
                wn = w0 + A @ xn
                if (xn > 0).all() and (wn > 0).all() and \
                        (probs * np.log(wn)).sum() + mu * np.log(xn).sum() >= f0 + 0.25 * s * dec:
                    accepted = True
                    break
                s *= 0.5
            if not accepted:
                break
            x = xn
    return x


def kelly_targets(p: np.ndarray, ask: np.ndarray, bid: np.ndarray, held_yes: np.ndarray,
                  held_no: np.ndarray, kelly_cash: float,
                  sides: str = "both") -> tuple[np.ndarray, np.ndarray]:
    """Additional YES / NO contracts maximising sum_j p_j log(W_j) over outcomes j = 'market j
    wins' plus 'none of these', with W the Kelly sub-bankroll's wealth in each outcome.
    Only legs passing the edge test may be bought. sides = 'yes' / 'no' restricts new purchases
    to one side (exploratory; the registered rules use 'both'). Solved by `_kelly_newton` (I12:
    replaced an L-BFGS-B solve whose result differed across scipy builds); legs below MIN_LEG
    contracts are set to 0."""
    n = len(p)
    p = np.asarray(p, float)
    ask, bid = np.asarray(ask, float), np.asarray(bid, float)
    cy = ask + np.array([fee_pc(a) for a in ask])
    cn = (1 - bid) + np.array([fee_pc(1 - b) for b in bid])
    ok_y = (p - cy >= EDGE) & (ask < 1)
    ok_n = ((1 - p) - cn >= EDGE) & (bid > 0)
    if sides == "yes":
        ok_n[:] = False
    elif sides == "no":
        ok_y[:] = False
    iy, inn = np.flatnonzero(ok_y), np.flatnonzero(ok_n)
    if len(iy) + len(inn) == 0 or kelly_cash <= 0:
        return np.zeros(n), np.zeros(n)
    # solve in units of the Kelly sub-bankroll (sizes scale with it)
    sc = kelly_cash
    hy, hn = np.asarray(held_yes, float) / sc, np.asarray(held_no, float) / sc
    probs = np.append(p, max(0.0, 1 - p.sum()))
    # wealth in outcome j (market j wins; last = none of these) = w0_j + (A x)_j
    w0 = 1.0 + hn.sum() - np.append(hn, 0) + np.append(hy, 0)
    A = np.zeros((n + 1, len(iy) + len(inn)))
    A[iy, np.arange(len(iy))] = 1.0                 # a YES leg pays in its own outcome
    A[:, len(iy):] = 1.0                            # a NO leg pays in every other outcome
    A[inn, len(iy) + np.arange(len(inn))] = 0.0
    A -= np.r_[cy[iy], cn[inn]]
    x = _kelly_newton(A, w0, probs)
    x = np.where(x * sc < MIN_LEG, 0.0, x)
    dy, dn = np.zeros(n), np.zeros(n)
    dy[iy], dn[inn] = x[:len(iy)], x[len(iy):]
    return dy * sc, dn * sc

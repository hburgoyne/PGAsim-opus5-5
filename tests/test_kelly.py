"""Deterministic Kelly solver (pgasim.markets.backtest.kelly_targets, I12): optimality (KKT),
no worse than the previous L-BFGS-B solve, and golden whole-contract sizes."""
import numpy as np
import pytest
from scipy.optimize import minimize

from pgasim.markets.backtest import EDGE, contracts, fee_pc, kelly_targets

P = np.array([0.30, 0.10, 0.12, 0.10, 0.08, 0.05, 0.05, 0.04, 0.03, 0.03])
ASK = np.array([0.22, 0.24, 0.09, 0.11, 0.05, 0.06, 0.03, 0.05, 0.04, 0.02])
BID = ASK - 0.02


def costs(ask, bid):
    return ask + 0.07 * ask * (1 - ask), (1 - bid) + 0.07 * bid * (1 - bid)


def wealth(p, ask, bid, hy, hn, kc, dy, dn):
    cy, cn = costs(ask, bid)
    cash = kc - (dy * cy).sum() - (dn * cn).sum()
    yt, nt = hy + dy, hn + dn
    return cash + nt.sum() - np.append(nt, 0) + np.append(yt, 0)


def utility(p, ask, bid, hy, hn, kc, dy, dn):
    w = wealth(p, ask, bid, hy, hn, kc, dy, dn)
    return float((np.append(p, max(0, 1 - p.sum())) * np.log(np.maximum(w, 1e-12))).sum())


def old_solver(p, ask, bid, hy, hn, kc):
    """The replaced L-BFGS-B solve (reference only)."""
    n = len(p)
    cy = ask + np.array([fee_pc(a) for a in ask])
    cn = (1 - bid) + np.array([fee_pc(1 - b) for b in bid])
    iy = np.flatnonzero((p - cy >= EDGE) & (ask < 1))
    inn = np.flatnonzero(((1 - p) - cn >= EDGE) & (bid > 0))
    probs = np.append(p, max(0.0, 1 - p.sum()))

    def obj(x):
        dy, dn = np.zeros(n), np.zeros(n)
        dy[iy], dn[inn] = x[:len(iy)], x[len(iy):]
        w = wealth(p, ask, bid, hy / kc, hn / kc, 1.0, dy, dn)
        return 1e9 if (w <= 1e-9).any() else -(probs * np.log(w)).sum()
    r = minimize(obj, np.zeros(len(iy) + len(inn)), method="L-BFGS-B", bounds=[(0, None)] * (len(iy) + len(inn)))
    dy, dn = np.zeros(n), np.zeros(n)
    dy[iy], dn[inn] = r.x[:len(iy)], r.x[len(iy):]
    return dy * kc, dn * kc


def problems():
    rng = np.random.default_rng(3)
    out = [(P, ASK, BID, np.zeros(10), np.zeros(10), 250.0),
           (P, ASK, BID, np.r_[50.0, np.zeros(9)], np.zeros(10), 250.0)]
    for _ in range(20):
        n = 40
        m = np.clip(rng.dirichlet(np.ones(n) * 0.3), 0.001, 0.9)
        model = m * np.exp(rng.normal(0, 0.5, n))
        model /= model.sum()
        ask = np.round(np.minimum(m + 0.01, 0.99), 2)
        bid = np.round(np.maximum(m - 0.01, 0), 2)
        hy = np.where(rng.random(n) < 0.1, rng.integers(0, 100, n), 0).astype(float)
        out.append((model, ask, bid, hy, np.zeros(n), 250.0))
    return out


def test_kkt_conditions():
    for p, ask, bid, hy, hn, kc in problems():
        dy, dn = kelly_targets(p, ask, bid, hy, hn, kc)
        w = wealth(p, ask, bid, hy, hn, kc, dy, dn) / kc
        probs = np.append(p, max(0.0, 1 - p.sum()))
        cy, cn = costs(ask, bid)
        n = len(p)
        for j in range(n):
            # marginal utility of one more contract (in Kelly-cash units) of each leg
            gy = probs[j] / w[j] - cy[j] * (probs / w).sum()
            gn = (probs / w).sum() - probs[j] / w[j] - cn[j] * (probs / w).sum()
            for g, x in ((gy, dy[j]), (gn, dn[j])):
                if x > 0:
                    assert abs(g) < 1e-5
        # no allowed leg left at zero with positive marginal utility
        ok_y = (p - cy >= EDGE) & (ask < 1)
        for j in np.flatnonzero(ok_y & (dy == 0)):
            assert probs[j] / w[j] - cy[j] * (probs / w).sum() < 1e-5


def test_not_worse_than_previous_solver():
    for p, ask, bid, hy, hn, kc in problems():
        new = kelly_targets(p, ask, bid, hy, hn, kc)
        old = old_solver(p, ask, bid, hy, hn, kc)
        assert utility(p, ask, bid, hy, hn, kc, *new) >= utility(p, ask, bid, hy, hn, kc, *old) - 1e-9


@pytest.mark.parametrize("hy, kc, yes, no", [
    (np.zeros(10), 250.0, [92, 0, 82, 0, 144, 0, 159, 0, 0, 0], [0, 110, 0, 0, 0, 0, 0, 0, 0, 0]),
    (np.r_[50.0, np.zeros(9)], 250.0, [46, 0, 86, 0, 150, 0, 166, 0, 0, 0], [0, 115, 0, 0, 0, 0, 0, 0, 0, 0]),
    (np.zeros(10), 2500.0, [923, 0, 824, 0, 1441, 0, 1592, 0, 0, 0], [0, 1107, 0, 0, 0, 0, 0, 0, 0, 0]),
])
def test_golden_sizes(hy, kc, yes, no):
    dy, dn = kelly_targets(P, ASK, BID, hy, np.zeros(10), kc)
    assert [contracts(x) for x in dy] == yes and [contracts(x) for x in dn] == no


def test_contracts_rounding():
    assert contracts(4.9999999) == 5          # solver noise below 1e-6 contract
    assert contracts(4.99) == 4
    assert contracts(0.0) == 0 and contracts(-1e-9) == 0

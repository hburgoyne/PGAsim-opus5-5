"""Invariants for the hole model, the round-leader simulator and the paper book."""
import pickle

import numpy as np
import pytest

from pgasim.http import REPO
from pgasim.markets.backtest import Book, audit_book, fee
from pgasim.models.holes import SLOPE, sample
from pgasim.models.roundsim import PRIOR_PAR, RoundState, simulate_leader

TABLES = REPO / "data" / "processed" / "hole_tables.pkl"


@pytest.fixture(scope="module")
def tables():
    return pickle.load(open(TABLES, "rb"))


def _round(tables, skill, n=20000, seed=0):
    rng = np.random.default_rng(seed)
    tot = 0
    for par, k in ((3, 4), (4, 10), (5, 4)):
        m = np.full((n, k), PRIOR_PAR[par] - SLOPE[par] * skill)
        tot = tot + sample(tables, np.full(m.shape, par), m, rng.random(m.shape)).sum(1)
    return tot


def test_skill_gap_transmitted_in_full(tables):
    # a 4-stroke rating gap must be ~4 strokes per round in the simulator (ratings scale)
    gap = (_round(tables, 0.0) - _round(tables, 4.0)).mean()
    assert abs(gap - 4.0) < 0.15


def test_better_player_leads_more_and_ties_split(tables):
    n = 2
    rem = np.zeros((n, 1, 3))
    rem[:, 0] = (4, 10, 4)
    cond = np.zeros((1, 2, 3)) + np.array([PRIOR_PAR[3], PRIOR_PAR[4], PRIOR_PAR[5]])
    s = RoundState(np.zeros(n), np.ones(n, bool), np.array([0.0, 3.0]), rem, -np.ones((n, 1), int), cond)
    p = simulate_leader(s, tables, 4000, np.random.default_rng(1))
    assert abs(p.sum() - 1) < 1e-9 and p[1] > p[0]
    # nothing left to play: tied leaders share, a player behind gets nothing
    s = RoundState(np.array([-3.0, -3.0, -1.0]), np.ones(3, bool), np.zeros(3), np.zeros((3, 1, 3)),
                   -np.ones((3, 1), int), cond)
    assert np.allclose(simulate_leader(s, tables, 10), [0.5, 0.5, 0.0])


def test_fee_rounds_up_per_order_and_book_audit():
    assert fee(0.02, 1) == 0.01 and fee(0.5, 100) == 1.75 and fee(0.5, 0) == 0.0
    b = Book(100.0)
    b.trade(None, "A", "yes", "buy", 10, 0.30)
    b.trade(None, "B", "no", "buy", 5, 0.80)
    b.trade(None, "A", "yes", "sell", 4, 0.40)
    b.settle({"A": 1.0, "B": 0.0})
    audit_book(b, 100.0)
    expected = 100 - 3.0 - fee(0.30, 10) - 4.0 - fee(0.80, 5) + 1.6 - fee(0.40, 4) + 6 + 5
    assert abs(b.cash - expected) < 1e-9
    b.ledger[0] = b.ledger[0][:6] + (0.0,) + b.ledger[0][7:]      # tampered fee is caught
    with pytest.raises(AssertionError):
        audit_book(b, 100.0)

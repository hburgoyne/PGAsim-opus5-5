"""season_summary (pgasim/markets/report.py) on a hand-computed example."""
import math

import pytest

from pgasim.markets.report import season_summary

ROWS = [dict(event="e1", half="fit", R_acc=0.10, yes_pnl=12.0, no_pnl=-2.0),
        dict(event="e1", half="fit", R_acc=-0.05, yes_pnl=-6.0, no_pnl=1.0),
        dict(event="e2", half="test", R_acc=0.20, yes_pnl=0.0, no_pnl=25.0)]


def test_hand_computed_summary():
    s = season_summary(ROWS)
    assert s["rounds"] == 3 and s["events"] == 2
    assert s["multiple"] == pytest.approx(1.10 * 0.95 * 1.20)
    assert s["fit_multiple"] == pytest.approx(1.10 * 0.95)
    assert s["test_multiple"] == pytest.approx(1.20)
    assert s["drop_best"]["1"] == pytest.approx(1.10 * 0.95)      # without the +20 % round
    assert s["drop_best"]["3"] is None                             # nothing left after dropping 3 of 3
    assert s["drop_best"]["10"] is None
    assert s["top10_share"] == pytest.approx(1.0)
    lg = [math.log(1.10), math.log(0.95), math.log(1.20)]
    assert s["G"] == pytest.approx(sum(lg) / 3)
    # events resampled whole: the extreme draws are (e1, e1) and (e2, e2)
    s1, s2 = lg[0] + lg[1], lg[2]
    assert s["multiple_ci"] == pytest.approx([math.exp(2 * s1), math.exp(2 * s2)])
    assert s["G_ci"] == pytest.approx([s1 / 2, s2])
    assert s["yes_pnl"] == pytest.approx(6.0) and s["no_pnl"] == pytest.approx(24.0)


def test_deterministic_and_empty():
    assert season_summary(ROWS) == season_summary(ROWS)
    assert season_summary([], "R")["rounds"] == 0

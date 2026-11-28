import numpy as np
import pandas as pd

from pgasim.markets.audit import linear_devig, phase_of, power_devig, quote_grid


def test_power_devig_sums_to_one_and_keeps_order():
    p = np.array([0.30, 0.20, 0.10, 0.05] + [0.01] * 50)
    q = power_devig(p)
    assert abs(q.sum() - 1) < 1e-9
    assert np.all(np.diff(q[:4]) < 0)
    # with an overround, the power method takes relatively more from longshots than linear does
    lin = linear_devig(p)
    assert q[0] / lin[0] > 1 and q[-1] / lin[-1] < 1


def test_quote_grid_forward_fills_and_drops_placeholders():
    t = pd.to_datetime(["2026-01-01 00:00", "2026-01-01 03:00"], utc=True)
    c = pd.DataFrame(dict(event_ticker="E", ticker=["A", "A"], time=t,
                          bid_close=[0.10, 0.12], ask_close=[0.11, 0.13]))
    c = pd.concat([c, pd.DataFrame(dict(event_ticker="E", ticker=["B"], time=t[:1],
                                        bid_close=[0.0], ask_close=[0.49]))])
    bid, ask = quote_grid(c, "E")
    assert len(bid) == 4                       # hourly grid 00..03
    assert bid.loc[t[0] + pd.Timedelta(hours=2), "A"] == 0.10   # carried forward
    assert bid["B"].isna().all()               # 0 / 49c placeholder dropped


def test_phase_of():
    starts = pd.DataFrame(dict(round=[1, 2], start=pd.to_datetime(
        ["2026-01-01 12:00", "2026-01-02 12:00"], utc=True)))
    times = pd.Series(pd.to_datetime(["2026-01-01 11:00", "2026-01-01 13:00",
                                      "2026-01-02 13:00"], utc=True))
    assert list(phase_of(times, starts)) == ["pre", "R1", "R2"]


def test_quote_grid_keeps_bid_only_quotes():
    c = pd.DataFrame(dict(event_ticker="E", ticker="A", time=pd.to_datetime(
        ["2026-01-01 10:00", "2026-01-01 11:00"], utc=True), bid_close=[0.10, 0.95], ask_close=[0.12, 1.0]))
    bid, ask = quote_grid(c, "E")
    assert bid.iloc[-1]["A"] == 0.95 and ask.iloc[-1]["A"] == 1.0     # not masked, not the 10:00 quote

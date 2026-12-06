import numpy as np
import pandas as pd
import pytest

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


def test_quote_grid_no_ask_rule():
    """No ask ($1): kept as mid (bid + 1) / 2 with a bid >= 50c (near-certain leader), else dropped."""
    t = pd.to_datetime(["2026-01-01 00:00"], utc=True)
    c = pd.DataFrame(dict(event_ticker="E", ticker=["A", "B", "C"], time=list(t) * 3,
                          bid_close=[0.97, 0.01, 0.0], ask_close=[1.0, 1.0, 1.0]))
    bid, ask = quote_grid(c, "E")
    assert (bid.loc[t[0], "A"] + ask.loc[t[0], "A"]) / 2 == pytest.approx(0.985)
    assert np.isnan(bid.loc[t[0], "B"]) and np.isnan(bid.loc[t[0], "C"])


def test_phase_of():
    starts = pd.DataFrame(dict(round=[1, 2], start=pd.to_datetime(
        ["2026-01-01 12:00", "2026-01-02 12:00"], utc=True)))
    times = pd.Series(pd.to_datetime(["2026-01-01 11:00", "2026-01-01 13:00",
                                      "2026-01-02 13:00"], utc=True))
    assert list(phase_of(times, starts)) == ["pre", "R1", "R2"]


def _kalshi(rows):
    kev = pd.DataFrame([dict(event_ticker=t, title=ti, sub_title=st, competition=c) for t, ti, st, c, _ in rows])
    kmk = pd.DataFrame([dict(event_ticker=t, settlement_ts=pd.Timestamp(s, tz="UTC")) for t, _, _, _, s in rows])
    return kev, kmk


def test_match_events_picks_the_tournament_not_a_qualifier_or_opposite_field():
    from pgasim.markets.audit import match_events
    espn = pd.DataFrame(dict(
        event_id=["PGA", "OPEN", "CORALES"],
        name=["PGA Championship", "The Open", "Corales Puntacana Championship"],
        end=pd.to_datetime(["2026-05-17 07:00", "2026-07-19 07:00", "2026-07-19 07:00"], utc=True)))
    kev, kmk = _kalshi([
        # a U.S. Open qualifying playoff settled in the same week as the PGA Championship
        ("KXPGATOUR-USODALP26", "U.S. Open Final Qualifying Dallas Playoff Winner",
         "2026 U.S. Open Final Qualifying Dallas Playoff", "U.S. Open Final Qualifying Dallas Playoff",
         "2026-05-12 01:00"),
        ("KXPGATOUR-PGC26", "PGA Championship Winner", "2026 PGA Championship", "PGA Championship",
         "2026-05-17 23:00"),
        ("KXPGAWIN-PGC26LIV", "PGA Championship: Any LIV Golfer to Win", "LIV Golfers - PGA Championship",
         "PGA Championship", "2026-05-17 23:00"),
        # "The Open Championship" has no strong token; the opposite-field event is the other candidate
        ("KXPGATOUR-THOC26", "The Open Championship Winner", "2026 The Open Championship",
         "The Open Championship", "2026-07-19 18:00"),
        ("KXPGATOUR-COPC26", "Corales Puntacana Championship Winner", "2026 Corales Puntacana Championship",
         "Corales Puntacana Championship", "2026-07-19 22:00"),
    ])
    m = match_events(kev, kmk, espn).set_index("event_ticker").espn_id
    assert m.to_dict() == {"KXPGATOUR-PGC26": "PGA", "KXPGATOUR-THOC26": "OPEN", "KXPGATOUR-COPC26": "CORALES"}

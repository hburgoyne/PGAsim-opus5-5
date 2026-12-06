"""Hole timing (pgasim.data.snapshots.hole_times, pgasim.data.timing) and OTHER-hole par recovery."""
import numpy as np
import pandas as pd
import pytest

from pgasim.data import timing
from pgasim.data.build import recover_par
from pgasim.data.snapshots import EventData, LAG, PACE, hole_times, pace_group

T0 = pd.Timestamp("2026-05-07 12:00", tz="UTC")
MIN = pd.Timedelta(minutes=1)


def _event(eid, day, players, n_rounds=1, group_of=None, tee_gap=10):
    """Synthetic rounds + holes: players in tee groups of `group_of` (default: all together)."""
    group_of = group_of or len(players)
    rr, hh = [], []
    for r in range(1, n_rounds + 1):
        for i, p in enumerate(players):
            tee = day + pd.Timedelta(days=r - 1) + pd.Timedelta(minutes=tee_gap * (i // group_of))
            rr.append(dict(event_id=eid, player_id=p, round=r, tee_time=tee, start_hole=1, is_playoff=False))
            for k in range(1, 19):
                hh.append(dict(event_id=eid, player_id=p, round=r, order=k, hole=k, strokes=4.0, par=4.0))
    return pd.DataFrame(rr), pd.DataFrame(hh)


@pytest.fixture
def no_anchors(monkeypatch):
    empty = (pd.DataFrame(columns=["player_id", "round", "finish"]), pd.Series(dtype=object))
    monkeypatch.setattr(timing, "load_anchors", lambda eid: empty)


def test_running_max_does_not_leak_across_events(no_anchors):
    # the same player in a later event (E1) and an earlier one (E2): E2's times must stay E2's
    r1, h1 = _event("E1", T0 + pd.Timedelta(days=30), ["p1", "p2"])
    r2, h2 = _event("E2", T0, ["p1", "p2"])
    ht = hole_times(pd.concat([r1, r2]), pd.concat([h1, h2]))
    e2 = ht[ht.event_id == "E2"]
    assert e2.done_time.max() < T0 + pd.Timedelta(hours=8)
    # nominal: tee + order * PACE + LAG
    first = e2[(e2.player_id == "p1") & (e2["order"] == 1)].done_time.iloc[0]
    assert abs(first - T0 - pd.Timedelta(minutes=PACE[2] + LAG[2])) < pd.Timedelta(seconds=1)


def test_shared_tee_group_of_six_is_a_threesome():
    # three courses sharing tee times: 6 players per (tee, start hole) in one slot, threesomes elsewhere
    r = pd.DataFrame(dict(event_id="E", round=1, start_hole=1, player_id=[f"p{i}" for i in range(12)],
                          tee_time=[T0] * 6 + [T0 + 10 * MIN] * 3 + [T0 + 20 * MIN] * 3))
    g = pace_group(r)
    assert (g.iloc[:6] == 3).all() and (g.iloc[6:] == 3).all()
    single = pd.DataFrame(dict(event_id="E", round=1, start_hole=1, player_id=["a"], tee_time=[T0]))
    assert pace_group(single).iloc[0] == 2


def _one_round(n_groups=6):
    r, h = _event("E", T0, [f"p{i}" for i in range(3 * n_groups)], group_of=3)
    return hole_times(r, h, anchors=False)


def test_retime_never_moves_earlier():
    h = _one_round()
    rng = np.random.default_rng(0)
    nomfin = h.groupby("player_id").done_time.max()
    pl = rng.choice(nomfin.index, 6, replace=False)
    groups = pd.DataFrame(dict(player_id=pl, round=1,
                               finish=pd.DatetimeIndex(nomfin[pl]) + pd.to_timedelta(rng.normal(0, 60, 6), unit="min")))
    rl = pd.Series([h.done_time.max() - pd.Timedelta(hours=1)], index=[1], dtype=object)
    new = timing.retime(h, groups, rl)
    assert (new >= h.done_time).all()


def test_delay_step_only_from_the_anchor_on():
    h = _one_round()
    nomfin = h.groupby("player_id").done_time.max().sort_values()
    a, b = nomfin.index[2], nomfin.index[11]           # groups 1 and 4: on time, then 2 h late
    groups = pd.DataFrame(dict(player_id=[a, b], round=1,
                               finish=[nomfin[a] - 5 * MIN, nomfin[b] + pd.Timedelta(hours=2)]))
    new = timing.retime(h, groups, pd.Series(dtype=object))
    add = (new - h.done_time) / MIN
    assert (add[h.done_time <= nomfin[a]] == 0).all()
    assert np.allclose(add[h.done_time > nomfin[a]], 120)


def test_round_leader_bound_last_hour_or_whole_round():
    h = _one_round()
    end = h.done_time.max()
    rl = pd.Series([end + 30 * MIN], index=[1], dtype=object)
    # no staggered anchor: a small late close delays every hole (lateness may have built up all day)
    small = timing.retime(h, pd.DataFrame(columns=["player_id", "round", "finish"]), rl)
    assert np.allclose((small - h.done_time) / MIN, 30)
    # an on-time staggered anchor: only the round's last estimated hour takes the residual
    nomfin = h.groupby("player_id").done_time.max().sort_values()
    a = nomfin.index[0]
    ontime = pd.DataFrame(dict(player_id=[a], round=1, finish=[nomfin[a] - 5 * MIN]))
    add = (timing.retime(h, ontime, rl) - h.done_time) / MIN
    last = h.done_time >= end - pd.Timedelta(hours=1)
    assert np.allclose(add[last], 30) and (add[~last] == 0).all()
    big = timing.retime(h, pd.DataFrame(columns=["player_id", "round", "finish"]),
                        pd.Series([end + pd.Timedelta(hours=timing.SUSPEND_H)], index=[1], dtype=object))
    assert np.allclose((big - h.done_time) / MIN, 60 * timing.SUSPEND_H)


def test_tied_anchors_share_the_late_residual():
    # two groups teeing at once from tees 1 and 10: same estimated finish; one on time, one 3 h late
    r = pd.DataFrame(dict(event_id="E", round=1, player_id=["a1", "a2", "b1", "b2"],
                          tee_time=[T0] * 4, start_hole=[1, 1, 10, 10], is_playoff=False))
    h = pd.DataFrame([dict(event_id="E", player_id=p, round=1, order=k, hole=k, strokes=4.0, par=4.0)
                      for p in r.player_id for k in range(1, 19)])
    h = hole_times(r, h, anchors=False)
    nomfin = h.groupby("player_id").done_time.max()
    for order in (["a1", "b1"], ["b1", "a1"]):         # whatever the anchor order
        groups = pd.DataFrame(dict(player_id=order, round=1,
                                   finish=[nomfin[p] + (pd.Timedelta(hours=3) if p == "b1" else -MIN)
                                           for p in order]))
        new = timing.retime(h, groups, pd.Series(dtype=object))
        fin = new.groupby(h.player_id).max()
        assert fin["b1"] >= nomfin["b1"] + pd.Timedelta(hours=3)
        assert fin["a1"] >= nomfin["a1"] + pd.Timedelta(hours=3)     # cannot tell the groups apart


def test_suspension_delays_only_the_tail_after_on_time_anchors():
    h = _one_round()
    nomfin = h.groupby("player_id").done_time.max().sort_values()
    a = nomfin.index[8]                                  # group 3 finished on time
    A = nomfin[a] - 5 * MIN
    groups = pd.DataFrame(dict(player_id=[a], round=1, finish=[A]))
    end = h.done_time.max()
    rl = pd.Series([end + pd.Timedelta(hours=10)], index=[1], dtype=object)
    new = timing.retime(h, groups, rl)
    add = (new - h.done_time) / MIN
    cut = A - pd.Timedelta(minutes=timing.TAIL_MARGIN_MIN)
    assert (add[h.done_time <= cut] == 0).all()
    assert np.allclose(add[h.done_time > cut], 600)
    # no on-time anchor (the only anchor is late): the whole round is delayed
    late = pd.DataFrame(dict(player_id=[a], round=1, finish=[nomfin[a] + pd.Timedelta(hours=2)]))
    add2 = (timing.retime(h, late, rl) - h.done_time) / MIN
    assert (add2 >= 600 - 1e-9).all()


def test_suspect_rounds_are_the_whole_round_cases(monkeypatch):
    r, h = _event("E", T0, [f"p{i}" for i in range(9)], n_rounds=3, group_of=3)
    base = hole_times(r, h, anchors=False)
    ends = base.groupby("round").done_time.max()
    first = base[base["round"] == 1].groupby("player_id").done_time.max().sort_values().index[0]
    groups = pd.DataFrame(dict(player_id=[first], round=1,
                               finish=[base[(base.player_id == first) & (base["round"] == 1)].done_time.max()]))
    rl = pd.Series([ends[1] + pd.Timedelta(hours=5),      # suspended, but an on-time anchor: tail only
                    ends[2] + pd.Timedelta(hours=5),      # suspended, no anchor: suspect
                    ends[3] + pd.Timedelta(minutes=20)],  # on time
                   index=[1, 2, 3], dtype=object)
    monkeypatch.setattr(timing, "load_anchors", lambda eid: (groups, rl))
    s = timing.suspect_rounds(base)
    assert list(zip(s.event_id, s["round"])) == [("E", 2)]
    assert s.close.iloc[0] == rl[2]
    t = base[base["round"] == 2].done_time
    m = timing.suspect_mask(["E", "E", "X"], [t.min(), ends[3] + pd.Timedelta(hours=9), t.min()], s)
    assert list(m) == [True, False, False]


def test_retime_never_before_pace_or_anchor(monkeypatch):
    rng = np.random.default_rng(1)
    h = _one_round(8)
    nomfin = h.groupby("player_id").done_time.max()
    for _ in range(20):
        pl = rng.choice(nomfin.index, 8, replace=False)
        fin = pd.DatetimeIndex(nomfin[pl]) + pd.to_timedelta(rng.choice([-20, 0, 30, 400], 8), unit="min")
        groups = pd.DataFrame(dict(player_id=pl, round=1, finish=fin))
        rl = pd.Series([h.done_time.max() + pd.Timedelta(hours=float(rng.choice([0.5, 3, 12])))],
                       index=[1], dtype=object)
        new = timing.retime(h, groups, rl)
        assert (new >= h.done_time).all()
        got = new.groupby(h.player_id).max()
        assert all(got[p] >= f for p, f in zip(pl, fin))


def test_suspended_round_pushes_next_round(monkeypatch):
    r, h = _event("E", T0, ["p1", "p2", "p3"], n_rounds=2)
    base = hole_times(r, h, anchors=False)
    end1 = base[base["round"] == 1].done_time.max()
    rl = pd.Series([end1 + pd.Timedelta(hours=26)], index=[1], dtype=object)   # finished the next day
    monkeypatch.setattr(timing, "load_anchors",
                        lambda eid: (pd.DataFrame(columns=["player_id", "round", "finish"]), rl))
    ht = hole_times(r, h)
    assert ht[ht["round"] == 1].done_time.max() == end1 + pd.Timedelta(hours=26)
    r2 = ht[ht["round"] == 2]
    assert (r2.done_time >= end1 + pd.Timedelta(hours=26)).all()      # round 2 pushed behind round 1
    # still monotone per player in (round, order)
    for _, g in ht.groupby("player_id"):
        assert g.sort_values(["round", "order"]).done_time.is_monotonic_increasing


def test_observed_times_replace_the_estimate(monkeypatch):
    r, h = _event("E", T0, ["p1", "p2"])
    obs = pd.DataFrame(dict(player_id=["p1"], round=[1], order=[1], done_time=[T0 + 2 * MIN]))
    monkeypatch.setattr(timing, "observed", lambda eid: obs)
    ht = hole_times(r, h)
    assert ht[(ht.player_id == "p1") & (ht["order"] == 1)].done_time.iloc[0] == T0 + 2 * MIN


def test_median3_sensitivity_is_earlier(no_anchors):
    r, h = _event("E", T0, ["p1", "p2", "p3"])
    a, b = hole_times(r, h, mode="median3"), hole_times(r, h, mode="primary")
    assert (a.done_time < b.done_time).all()
    with pytest.raises(ValueError):
        hole_times(r, h, mode="fast")


def test_recover_par():
    rows = []
    for p in range(10):                                  # 10 players mark hole 1 as a par 4
        rows.append(dict(event_id="E", player_id=f"p{p}", round=1, order=1, hole=1, strokes=4.0, par=4.0))
    rows.append(dict(event_id="E", player_id="x", round=1, order=1, hole=1, strokes=9.0, par=np.nan))
    # hole 2: par marks disagree (multi-course), so the round's to-par decides
    for p, par in [("p0", 3.0), ("p1", 5.0)]:
        rows.append(dict(event_id="E", player_id=p, round=1, order=2, hole=2, strokes=par, par=par))
    rows.append(dict(event_id="E", player_id="y", round=1, order=1, hole=1, strokes=4.0, par=4.0))
    rows.append(dict(event_id="E", player_id="y", round=1, order=2, hole=2, strokes=8.0, par=np.nan))
    # z: round to-par would give par 2 for an "OTHER" hole -> invalid, stays NaN
    rows.append(dict(event_id="E", player_id="z", round=1, order=1, hole=1, strokes=4.0, par=4.0))
    rows.append(dict(event_id="E", player_id="z", round=1, order=2, hole=2, strokes=8.0, par=np.nan))
    # w: strokes - par < 3 (e.g. a 0-stroke placeholder): rejected even though the mode exists
    rows.append(dict(event_id="E", player_id="w", round=1, order=1, hole=1, strokes=0.0, par=np.nan))
    holes = pd.DataFrame(rows)
    rs = pd.DataFrame(dict(event_id="E", player_id=["y", "z"], round=1, rval=[12.0, 12.0], rtopar=[4, 6]))
    out = recover_par(holes, rs).set_index(["player_id", "hole"]).par
    assert out[("x", 1)] == 4.0            # mode of the same hole
    assert out[("y", 2)] == 4.0            # 12 strokes, +4, other hole par 4 -> par 4
    assert np.isnan(out[("z", 2)])         # would be par 2
    assert np.isnan(out[("w", 1)])         # 0 strokes: not a big number


def test_historical_frame_never_shows_future_holes(no_anchors):
    from pgasim.live.feed import EventInfo, HistoricalFeed
    r, h = _event("E", T0, [f"p{i}" for i in range(9)], n_rounds=2, group_of=3)
    res = pd.DataFrame(dict(player_id=r.player_id.unique(), name=r.player_id.unique(), status="STATUS_FINISH",
                            position_display=["1"] + ["2"] * 8))
    f = HistoricalFeed.__new__(HistoricalFeed)
    f.ed = EventData("E", hole_times(r, h), res, 2)
    f.event = EventInfo("E", "E", 2026, 2, False, T0)
    f.rounds = r[["player_id", "round", "tee_time", "start_hole"]]
    f.res = res
    f.markets = pd.DataFrame(columns=["ticker", "player_id", "series", "result", "kind", "round"])
    f.candles = pd.DataFrame(columns=["ticker", "time", "bid_close", "ask_close", "ask_low", "bid_high",
                                      "volume"]).astype({"time": "datetime64[ns, UTC]", "volume": float})
    for t in pd.date_range(T0, T0 + pd.Timedelta(days=2), freq="37min"):
        fr = f.frame(t)
        assert (fr.holes.done_time <= t).all()
        assert len(fr.holes) == (f.ed.holes.done_time <= t).sum()


def test_timing_tag_names_non_default_outputs(monkeypatch):
    from pgasim.data.snapshots import tagged, timing_tag
    monkeypatch.delenv("PGASIM_TIMING", raising=False)
    monkeypatch.delenv("PGASIM_TIMING_ANCHORS", raising=False)
    assert timing_tag() == "" and tagged("/x/snapshots_1h.parquet").name == "snapshots_1h.parquet"
    monkeypatch.setenv("PGASIM_TIMING", "median3")
    assert tagged("/x/snapshots_1h.parquet").name == "snapshots_1h_median3.parquet"
    monkeypatch.setenv("PGASIM_TIMING_ANCHORS", "0")
    assert timing_tag() == "_median3_noanchors" and tagged("/x/playback").name == "playback_median3_noanchors"
    monkeypatch.setenv("PGASIM_TIMING", "bogus")
    with pytest.raises(ValueError):
        timing_tag()

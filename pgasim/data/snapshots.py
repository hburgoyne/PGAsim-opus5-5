"""Causal tournament state at a given time, from ESPN rounds + holes.

ESPN history has tee times but no per-hole timestamps, so each hole's completion time is
*estimated*: tee time + holes played x minutes per hole, where pace depends on group size
(threesomes ~16.7 min/hole, i.e. ~5 h a round; twosomes ~14 min/hole, ~4 h 15). This is an
assumption to validate against live recordings (docs/PROJECT_BRIEF.md section 6). Weather
suspensions are not visible in this data either: a suspended round is treated as if played
straight through, which is a known source of look-ahead around delays.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

MIN_PER_HOLE = {1: 14.0, 2: 14.0, 3: 16.7, 4: 17.5}   # by group size
DEFAULT_MIN_PER_HOLE = 16.7


def hole_times(rounds: pd.DataFrame, holes: pd.DataFrame) -> pd.DataFrame:
    """holes + estimated completion time of each hole (UTC) and the group size."""
    r = rounds[rounds.tee_time.notna() & (rounds.is_playoff != True)].copy()  # noqa: E712
    r["group"] = r.groupby(["event_id", "round", "tee_time", "start_hole"]).player_id.transform("size")
    r["min_per_hole"] = r.group.map(MIN_PER_HOLE).fillna(DEFAULT_MIN_PER_HOLE)
    h = holes.merge(r[["event_id", "player_id", "round", "tee_time", "min_per_hole", "group"]],
                    on=["event_id", "player_id", "round"], how="inner")
    h["done_time"] = h.tee_time + pd.to_timedelta(h["order"] * h.min_per_hole, unit="min")
    # holes are played in (round, order) sequence: completion times must not go backwards (a few
    # weather-disrupted events have inconsistent tee times, e.g. two rounds on one day)
    h = h.sort_values(["player_id", "round", "order"])
    h["done_time"] = h.groupby("player_id").done_time.cummax()
    return h


@dataclass
class EventData:
    event_id: str
    holes: pd.DataFrame      # one event's holes with done_time
    results: pd.DataFrame    # one event's final results
    n_rounds: int


def state_at(ed: EventData, t: pd.Timestamp) -> pd.DataFrame:
    """Per player at time t: to-par total, holes completed (total and in the current round),
    current round, and whether the player is still alive (not cut yet, as far as known at t)."""
    h = ed.holes
    done = h[h.done_time <= t]
    players = ed.results[["player_id", "name"]].copy()
    agg = done.groupby("player_id").agg(to_par=("strokes", "sum"), par=("par", "sum"),
                                        holes=("hole", "size"), last_round=("round", "max"))
    agg["to_par"] = agg.to_par - agg.par
    cur = done.merge(agg[["last_round"]], left_on="player_id", right_index=True)
    thru = cur[cur["round"] == cur.last_round].groupby("player_id").size().rename("thru")
    s = players.merge(agg.drop(columns="par"), left_on="player_id", right_index=True, how="left")
    s = s.merge(thru, left_on="player_id", right_index=True, how="left")
    s[["to_par", "holes", "thru"]] = s[["to_par", "holes", "thru"]].fillna(0)
    s["last_round"] = s.last_round.fillna(0).astype(int)
    s["alive"] = alive_at(ed, t).reindex(s.player_id).to_numpy()
    return s


def alive_at(ed: EventData, t: pd.Timestamp) -> pd.Series:
    """Whether each player is still in the event *as could be known at t*.

    * Missed-cut players drop out only once the whole field has finished the cut round (the cut
      line is not known before), never at the moment they finish their own round.
    * Withdrawals (fewer holes than the rounds they started) drop out 30 min after their last
      completed hole.
    """
    h = ed.holes
    res = ed.results.set_index("player_id")
    last = h.groupby("player_id").done_time.max()
    nholes = h.groupby("player_id").size()
    rounds_played = h.groupby("player_id")["round"].max()
    cut = res.status.eq("STATUS_CUT")
    cut_round = int(rounds_played[cut[cut].index.intersection(rounds_played.index)].mode().max()) \
        if cut.any() and len(cut[cut].index.intersection(rounds_played.index)) else None
    alive = pd.Series(True, index=res.index)
    if cut_round is not None:
        cut_time = h[h["round"] == cut_round].done_time.max()
        alive[cut & (t >= cut_time)] = False
    expected = pd.Series(18 * ed.n_rounds, index=res.index)
    if cut_round is not None:
        expected[cut] = 18 * cut_round
    # made cut, did not finish (secondary cut after R3): like the main cut, they leave only once
    # the whole field has finished that round, not 30 min after their own last hole
    mdf = res.status.eq("STATUS_MDF") & res.index.isin(rounds_played.index)
    if mdf.any():
        mdf_round = rounds_played.reindex(res.index)[mdf].astype(int)
        for rd, ids in mdf_round.groupby(mdf_round):
            mdf_time = h[h["round"] == rd].done_time.max()
            if t >= mdf_time:
                alive[ids.index] = False
        expected[mdf] = 18 * mdf_round
    wd = nholes.reindex(res.index).fillna(0) < expected
    wd_time = last.reindex(res.index) + pd.Timedelta(minutes=30)
    alive[wd & (wd_time.isna() | (t >= wd_time))] = False
    return alive


def snapshot_times(ed: EventData, freq: str = "1h") -> pd.DatetimeIndex:
    """Regular snapshot times from the first tee time to the last estimated hole."""
    a, b = ed.holes.tee_time.min(), ed.holes.done_time.max()
    if pd.isna(a) or pd.isna(b):
        return pd.DatetimeIndex([])
    ts = pd.date_range(a.ceil(freq), b, freq=freq)
    # keep only times during play: some hole was completed in the preceding interval
    dt = ed.holes.done_time.sort_values()
    lo = dt.searchsorted(ts - pd.Timedelta(freq))
    hi = dt.searchsorted(ts)
    keep = hi > lo
    return ts[keep]


def snapshot_table(ed: EventData, freq: str = "1h") -> pd.DataFrame:
    """state_at for every snapshot time of an event, vectorised. One row per (time, player)."""
    ts = snapshot_times(ed, freq)
    if len(ts) == 0:
        return pd.DataFrame()
    end = ed.holes.done_time.max()
    if ts[-1] < end:
        ts = ts.append(pd.DatetimeIndex([end]))
    h = ed.holes.sort_values(["player_id", "round", "order"])
    h = h.assign(rel=h.strokes - h.par)
    h = h[h.rel.notna()]          # a few hundred ESPN holes have no par / strokes
    out = []
    alive = {t: alive_at(ed, t) for t in ts}
    winner = set(ed.results.loc[ed.results.position_display == "1", "player_id"])
    for pid, g in h.groupby("player_id", sort=False):
        dt = g.done_time.to_numpy()
        cum = np.concatenate([[0.0], np.cumsum(g.rel.to_numpy(dtype=float))])
        rr = g["round"].to_numpy()
        rnd = np.concatenate([[0], rr])
        k = np.searchsorted(dt, ts.to_numpy(), side="right")
        # index (in holes played) where each hole's round started -> to-par within the round
        start = np.concatenate([[0], np.flatnonzero(np.diff(rr) != 0) + 1])
        start_of = np.concatenate([[0], np.repeat(start, np.diff(np.append(start, len(rr))))])
        s0 = start_of[k] if len(rr) else np.zeros_like(k)
        out.append(pd.DataFrame(dict(time=ts, player_id=pid, to_par=cum[k], holes=k,
                                     round=rnd[k], rnd_holes=np.where(k > 0, k - s0, 0),
                                     rnd_to_par=np.where(k > 0, cum[k] - cum[s0], 0.0))))
    df = pd.concat(out, ignore_index=True)
    df["alive"] = [alive[t].get(p, False) for t, p in zip(df.time, df.player_id)]
    df["won"] = df.player_id.isin(winner)
    df["event_id"] = ed.event_id
    df["holes_left"] = np.where(df.alive, 18 * ed.n_rounds - df.holes, 0)
    return df

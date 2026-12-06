"""Causal tournament state at a given time, from ESPN rounds + holes.

ESPN history has tee times but no per-hole timestamps, so each hole's completion time is
*estimated* (`hole_times`): tee time + holes played x PACE[g] + LAG[g], g = the tee group's size
(2 or 3). PACE is the fit-half median pace and LAG the 80th percentile of the extra time to the
finish (including ESPN / Kalshi posting), both fitted on Kalshi group-market close times by
scripts.fit_pace (registration T1), so the estimate errs late. Where Kalshi close times show a
round ran later than that (weather delays, suspended rounds), `pgasim.data.timing.retime` delays
the holes further (delay-only). Rounds without Kalshi anchors (everything before March 2026)
keep the pace estimate, so a suspension there is still treated as if played straight through
(KNOWN_ISSUES #5).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from pgasim.data import timing

# minutes; fitted by scripts.fit_pace on events starting before 2026-07-01 (registration T1)
PACE = {2: 14.22, 3: 17.50}       # median minutes per hole by group size
LAG = {2: 10.0, 3: 33.0}          # q80 of (finish - tee - 18 PACE): added once per round
# sensitivity (T1, not the primary estimate): median pace + a 3-minute posting lag
MEDIAN_LAG = {2: 3.0, 3: 3.0}
TIMING_MODES = ("primary", "median3")


def timing_tag() -> str:
    """Filename suffix of the hole-timing settings in the environment: "" for the primary estimate
    with anchors (the default), else "_median3" (PGASIM_TIMING=median3) and / or "_noanchors"
    (PGASIM_TIMING_ANCHORS=0). Every table derived from `hole_times` is written and read under it,
    so a T1 sensitivity run writes a parallel file set instead of overwriting the primary one."""
    mode = os.environ.get("PGASIM_TIMING", "primary")
    if mode not in TIMING_MODES:
        raise ValueError(f"timing mode {mode!r} not in {TIMING_MODES}")
    anchors = os.environ.get("PGASIM_TIMING_ANCHORS", "1") != "0"
    return ("" if mode == "primary" else f"_{mode}") + ("" if anchors else "_noanchors")


def tagged(path) -> Path:
    """`path` with timing_tag() inserted before its suffix (a directory: appended to its name)."""
    path = Path(path)
    return path.with_name(path.stem + timing_tag() + path.suffix)


def pace_group(r: pd.DataFrame) -> pd.Series:
    """Group size used for pace, per row of rounds (event_id, round, tee_time, start_hole).

    A "group" of more than 4 at one tee time and starting hole means several courses share tee
    times (multi-course events): use the event-round's modal size among groups of at most 4
    (3 if none). Singles count as twosomes and foursomes as threesomes (clipped to 2..3)."""
    size = r.groupby(["event_id", "round", "tee_time", "start_hole"], dropna=False).player_id.transform("size")
    g = size.where(size <= 4)
    modal = g.groupby([r.event_id, r["round"]]).transform(
        lambda s: s.mode().iloc[0] if s.notna().any() else 3.0)
    return g.fillna(modal).fillna(3.0).clip(2, 3).astype(int)


def hole_times(rounds: pd.DataFrame, holes: pd.DataFrame, mode: str | None = None,
               anchors: bool | None = None) -> pd.DataFrame:
    """holes + estimated completion time of each hole (UTC), the tee group size and pace group.

    mode: "primary" (PACE + LAG, the default) or "median3" (PACE + 3 min, the T1 sensitivity
    bound in the other direction); default from the environment variable PGASIM_TIMING.
    anchors: apply the delay-only corrections of pgasim.data.timing (default on; the environment
    variable PGASIM_TIMING_ANCHORS=0 turns them off).
    """
    mode = mode or os.environ.get("PGASIM_TIMING", "primary")
    if mode not in TIMING_MODES:
        raise ValueError(f"timing mode {mode!r} not in {TIMING_MODES}")
    if anchors is None:
        anchors = os.environ.get("PGASIM_TIMING_ANCHORS", "1") != "0"
    lag = LAG if mode == "primary" else MEDIAN_LAG
    r = rounds[rounds.tee_time.notna() & (rounds.is_playoff != True)].copy()  # noqa: E712
    r["group"] = r.groupby(["event_id", "round", "tee_time", "start_hole"], dropna=False).player_id.transform("size")
    r["g"] = pace_group(r)
    h = holes.merge(r[["event_id", "player_id", "round", "tee_time", "group", "g"]],
                    on=["event_id", "player_id", "round"], how="inner")
    h["done_time"] = h.tee_time + pd.to_timedelta(h["order"] * h.g.map(PACE) + h.g.map(lag), unit="min")
    # holes are played in (round, order) sequence: completion times must not go backwards (a few
    # weather-disrupted events have inconsistent tee times, e.g. two rounds on one day). Per
    # (event, player): the running max must never carry over from one event to another.
    h = _monotone(h)
    if anchors and len(h):
        for eid, idx in h.groupby("event_id").groups.items():
            grp, rl = timing.load_anchors(eid)
            obs = timing.observed(eid)
            if len(grp) or len(rl) or len(obs):
                h.loc[idx, "done_time"] = timing.retime(h.loc[idx], grp, rl, obs)
        h = _monotone(h)
    return h


def _monotone(h: pd.DataFrame) -> pd.DataFrame:
    h = h.sort_values(["event_id", "player_id", "round", "order"])
    h["done_time"] = h.groupby(["event_id", "player_id"]).done_time.cummax()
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

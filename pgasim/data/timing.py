"""Corrections to the estimated hole completion times from observed finish times (registration T1).

ESPN history has tee times but no hole timestamps, so `pgasim.data.snapshots.hole_times` estimates
them from pace. Where a better source says a group finished *later* than estimated (weather
delays, suspended rounds finished the next day, slow rounds), the estimates are pushed back here.

Sources:
  * `timing_anchors.parquet` (written by scripts.fit_pace from Kalshi market close times, Mar-Nov
    2026 only): staggered group finishes (3-ball / head-to-head / round-score markets close ~3 min
    after the group finishes) and one round-leader close per event-round (an upper bound on the
    round's end: it can delay, never sharpen).
  * `suspect_rounds` / `suspect_table`: event-rounds whose whole round is delayed (round-leader
    close >= SUSPEND_H late and no on-time anchor); reported with and without them (T1).
  * `observed(event_id)`: a hook for observed per-hole times (live recordings, a paid feed); none
    are wired in yet, so it returns an empty table.

The correction is delay-only: an estimate is never moved earlier (except where an observed time
exists, which replaces it). Rounds with neither group anchors nor a round-leader close keep the
pace estimate. Live trading does not
use any of this: `LiveFeed` times holes by when they first appear in the recordings.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from pgasim.http import REPO

ANCHORS = REPO / "data" / "processed" / "timing_anchors.parquet"
FIT_END = pd.Timestamp("2026-07-01", tz="UTC")   # T1 fit half: events starting before this
STAGGER_MIN = 5.0      # an anchor counts only if no other tee group's anchor closes within 5 min
POST_LAG_MIN = 3.0     # Kalshi group market close - actual finish (typically 2-5 min)
SUSPEND_H = 2.0        # round-leader close >= 2 h after the estimated round end: suspended round
ONTIME_MIN = 60.0      # a staggered anchor with residual < 60 min shows its group finished on time
TAIL_MARGIN_MIN = 30.0  # suspension delay applies from 30 min before the last on-time finish on
LAST_HOUR = pd.Timedelta(hours=1)


@lru_cache(maxsize=1)
def _table() -> pd.DataFrame:
    if not ANCHORS.exists():     # without it every hole time would silently keep the pace estimate
        raise FileNotFoundError(f"{ANCHORS} is missing: run python -m scripts.fit_pace, or set "
                                "PGASIM_TIMING_ANCHORS=0 for the no-anchor sensitivity")
    a = pd.read_parquet(ANCHORS)
    a["event_id"] = a.event_id.astype(str)
    return a


def load_anchors(event_id: str) -> tuple[pd.DataFrame, pd.Series]:
    """(group finishes: player_id, round, finish; round-leader close by round) for one event."""
    a = _table()
    a = a[a.event_id == str(event_id)]
    g = a[(a.kind == "group") & a.staggered.astype(bool)]
    grp = pd.DataFrame(dict(player_id=g.player_id.astype(str).to_numpy(),
                            round=g["round"].astype(int).to_numpy(),
                            finish=(g.close - pd.Timedelta(minutes=POST_LAG_MIN)).to_numpy()))
    rl = a[a.kind == "round_leader"]
    return grp, pd.Series(rl.close.to_numpy(), index=rl["round"].astype(int).to_numpy(), dtype=object)


def suspect_rounds(h: pd.DataFrame) -> pd.DataFrame:
    """Event-rounds whose whole round is delayed by the suspension rule: round-leader close >=
    SUSPEND_H after the estimated round end and no on-time staggered anchor (registration T1,
    exclusion sensitivity). h: pace-estimated holes (hole_times(..., anchors=False)) of any events.
    Returns event_id, round, start (first tee time of the round), close (round-leader close)."""
    rows = []
    for eid, he in h.groupby("event_id"):
        groups, rl = load_anchors(eid)
        for r, close in rl.items():
            hr = he[he["round"] == r]
            if hr.empty:
                continue
            if (pd.Timestamp(close) - hr.done_time.max()).total_seconds() < SUSPEND_H * 3600:
                continue
            if _anchor_delays(hr, groups, r)[1] is None:
                rows.append(dict(event_id=str(eid), round=int(r), start=hr.tee_time.min(),
                                 close=pd.Timestamp(close)))
    return pd.DataFrame(rows, columns=["event_id", "round", "start", "close"])


def suspect_table() -> pd.DataFrame:
    """suspect_rounds over every event with round-leader anchors (from the processed tables)."""
    from pgasim.data.snapshots import hole_times          # snapshots imports this module
    a = _table()
    eids = list(a.loc[a.kind == "round_leader", "event_id"].astype(str).unique())
    if not eids:
        return suspect_rounds(pd.DataFrame(columns=["event_id", "round", "done_time", "tee_time"]))
    P = REPO / "data" / "processed"
    r = pd.read_parquet(P / "rounds.parquet", filters=[("event_id", "in", eids)])
    h = pd.read_parquet(P / "holes.parquet", filters=[("event_id", "in", eids)])
    return suspect_rounds(hole_times(r, h, anchors=False))


def suspect_mask(event_id, time, sus: pd.DataFrame) -> np.ndarray:
    """True where (event_id, time) falls in a suspect round, from its first tee time to its
    round-leader close (winner snapshots; exclusion sensitivity)."""
    eid = pd.Series(event_id).astype(str).to_numpy()
    t = pd.to_datetime(pd.Series(time), utc=True).dt.tz_convert(None).to_numpy()   # UTC, naive

    def utc(x):
        return pd.Timestamp(x).tz_convert("UTC").tz_localize(None).to_datetime64()
    out = np.zeros(len(eid), bool)
    for s in sus.itertuples(index=False):
        out |= (eid == str(s.event_id)) & (t >= utc(s.start)) & (t <= utc(s.close))
    return out


def observed(event_id: str) -> pd.DataFrame:
    """Observed hole completion times (player_id, round, order, done_time) for an event.

    Hook for a better source than the pace estimate (live recordings, a paid feed with hole
    timestamps). None is wired in yet."""
    return pd.DataFrame(columns=["player_id", "round", "order", "done_time"])


def _anchor_delays(hr: pd.DataFrame, groups: pd.DataFrame, r: int):
    """(delay in minutes per hole of round r from its staggered anchors, cut); cut = the latest
    actual finish of an on-time anchor - TAIL_MARGIN_MIN, None if no anchor is on time."""
    ar = groups[groups["round"] == r]
    nomfin = hr.groupby("player_id").done_time.max()
    fin = ar.player_id.map(nomfin)
    ok = fin.notna().to_numpy()
    if not ok.any():
        return np.zeros(len(hr)), None
    nf = pd.to_datetime(fin[ok], utc=True)
    act = pd.to_datetime(ar.finish[ok], utc=True)
    e = (act - nf).dt.total_seconds().to_numpy() / 60
    o = np.argsort(nf.to_numpy(), kind="stable")
    nn = nf.to_numpy()[o]
    c = np.maximum.accumulate(np.maximum(e[o], 0.0))
    c = c[np.searchsorted(nn, nn, side="right") - 1]     # tied estimated finishes share the max
    k = np.minimum(np.searchsorted(nn, hr.done_time.to_numpy(), side="left"), len(nn) - 1)
    ontime = act[e < ONTIME_MIN]
    cut = ontime.max() - pd.Timedelta(minutes=TAIL_MARGIN_MIN) if len(ontime) else None
    return c[k], cut


def retime(h: pd.DataFrame, groups: pd.DataFrame, rl: pd.Series,
           obs: pd.DataFrame | None = None) -> pd.Series:
    """Delay-only correction of one event's estimated hole times.

    h: holes of one event with player_id, round, order and done_time (the pace estimate, already
    monotone per player). Per round, each anchor's residual e = max(0, finish - estimated finish
    of that player's round); anchors are ordered by estimated finish and e is carried forward as a
    running maximum C; a hole estimated at t is delayed by C of the first anchor estimated to
    finish at or after t (after the last anchor: the overall maximum); anchors with the same
    estimated finish share their maximum residual. If the round-leader close is SUSPEND_H or more
    after the round's estimated end (suspended round), the holes estimated after A - TAIL_MARGIN_MIN
    are delayed by that residual, A = the latest actual finish of an on-time anchor (residual <
    ONTIME_MIN): play up to A is known to have happened on schedule. With no on-time anchor, every
    hole of the round is delayed (a "suspect" round, `suspect_rounds`). With a smaller positive
    residual, a round with no on-time anchor also has every hole delayed by it (lateness can build
    up through the day and nothing shows when); a round with an on-time anchor has the holes of
    its last estimated hour delayed by it. Observed times, where
    present, replace the estimate. Returns new done_time aligned to h.index; the caller re-applies
    the per-player running maximum.
    """
    out = h.done_time.copy()
    for r, hr in h.groupby("round"):
        nom = hr.done_time
        add, cut = _anchor_delays(hr, groups, r)
        if r in rl.index:
            end = nom.max()
            e_r = (pd.Timestamp(rl[r]) - end).total_seconds() / 60
            if e_r > 0 and cut is None:      # no on-time staggered anchor: lateness may build all day
                add = np.maximum(add, e_r)
            elif e_r >= SUSPEND_H * 60:
                add = np.where((nom > cut).to_numpy(), np.maximum(add, e_r), add)
            elif e_r > 0:
                add = np.where((nom >= end - LAST_HOUR).to_numpy(), np.maximum(add, e_r), add)
        out[hr.index] = nom + pd.to_timedelta(add, unit="min")
    if obs is not None and len(obs):
        key = ["player_id", "round", "order"]
        o = h[key].merge(obs.astype({"player_id": str}), on=key, how="left").set_index(h.index)
        out = out.where(o.done_time.isna(), pd.to_datetime(o.done_time, utc=True))
    return out

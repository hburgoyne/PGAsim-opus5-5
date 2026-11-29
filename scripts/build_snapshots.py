"""Hourly causal state of every player for every stroke-play event with tee times (2016+).

usage: python -m scripts.build_snapshots   -> data/processed/snapshots_1h.parquet
"""
from __future__ import annotations

import pandas as pd

from pgasim.data.snapshots import EventData, hole_times, snapshot_table
from pgasim.http import REPO

P = REPO / "data" / "processed"


def main(shift_min: float = 0.0, seasons: tuple | None = None, out=None) -> None:
    """shift_min: delay every estimated hole completion time by this many minutes (a robustness
    check on the hole-time estimates, scripts/check_hole_timing.py); seasons: (first, last)."""
    ev = pd.read_parquet(P / "events.parquet")
    rounds = pd.read_parquet(P / "rounds.parquet")
    holes = pd.read_parquet(P / "holes.parquet")
    res = pd.read_parquet(P / "results.parquet")
    ev = ev[(ev.season >= 2016) & (ev.scoring == "Medal") & ev.has_holes]
    if seasons:
        ev = ev[ev.season.between(*seasons)]
    parts = []
    for _, e in ev.iterrows():
        r = rounds[rounds.event_id == e.event_id]
        h = holes[holes.event_id == e.event_id]
        rs = res[res.event_id == e.event_id]
        # coverage over rounds actually played: since 2025 ESPN adds empty R3 placeholder rows
        # (no score, no tee time) for missed-cut players at majors, which used to drop them
        played = r[r.lb_strokes.fillna(0) > 0]
        if played.tee_time.notna().mean() < 0.9 or rs.position_display.eq("1").sum() != 1:
            continue
        # rounds actually played (weather can shorten an event): the winner's regulation rounds
        win_id = rs.loc[rs.position_display == "1", "player_id"].iloc[0]
        reg = r[(r.is_playoff != True) & r.lb_strokes.between(55, 95)]  # noqa: E712
        wr = reg[reg.player_id == win_id]["round"]
        if wr.empty:
            continue
        n_rounds = int(wr.max())
        # ESPN sometimes lacks a whole round of hole data (2019 RBC Canadian Open has no R3
        # holes): every player then looks withdrawn. Skip events where a round has many more
        # valid round scores than complete 18-hole rounds.
        full = h[h["round"] <= n_rounds].groupby(["round", "player_id"]).hole.nunique()
        full = (full >= 18).groupby(level=0).sum()
        scored = reg[reg["round"] <= n_rounds].groupby("round").player_id.nunique()
        if (scored.sub(full.reindex(scored.index).fillna(0)) > 15).any():
            continue
        ht = hole_times(r, h)
        if shift_min:
            ht["done_time"] = ht.done_time + pd.Timedelta(minutes=shift_min)
        ed = EventData(e.event_id, ht, rs, n_rounds)
        if ed.holes.empty:
            continue
        parts.append(snapshot_table(ed))
    df = pd.concat(parts, ignore_index=True)
    df.to_parquet(out or P / "snapshots_1h.parquet", index=False)
    print(f"snapshots: {len(df):,} rows, {df.event_id.nunique()} events, "
          f"{df.groupby('event_id').time.nunique().median():.0f} snapshots per event")


if __name__ == "__main__":
    main()

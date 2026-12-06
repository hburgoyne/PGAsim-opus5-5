"""The committed snapshots_1h matches the current hole-timing code (no network, a few seconds).

Recomputes the snapshots of three anchored 2026 events from the committed rounds / holes /
results and compares them with data/processed/snapshots_1h.parquet: a change to
pgasim/data/snapshots.py or pgasim/data/timing.py without `python -m scripts.build_snapshots`
fails here. Events: 401811954 (suspended round with an on-time tail and a sub-2 h whole-round
delay), 401850915 (sub-2 h whole-round delay, round-leader test half), 401811955 (tied anchors).
"""
import pandas as pd
import pytest

from pgasim.data.snapshots import EventData, hole_times, snapshot_table, timing_tag
from pgasim.http import REPO

P = REPO / "data" / "processed"
EVENTS = ["401811954", "401850915", "401811955"]


@pytest.mark.parametrize("eid", EVENTS)
def test_snapshots_match_current_timing_code(eid):
    if timing_tag():
        pytest.skip("non-default PGASIM_TIMING settings: the committed table is the primary one")
    f = [("event_id", "==", eid)]
    st = pd.read_parquet(P / "snapshots_1h.parquet", filters=f)
    assert len(st), f"{eid} missing from snapshots_1h"
    r = pd.read_parquet(P / "rounds.parquet", filters=f)
    h = pd.read_parquet(P / "holes.parquet", filters=f)
    res = pd.read_parquet(P / "results.parquet", filters=f)
    n = int(st.holes.add(st.holes_left).max() / 18)
    t = snapshot_table(EventData(eid, hole_times(r, h), res, n))
    m = st.merge(t, on=["time", "player_id"], how="outer", suffixes=("", "_new"), indicator=True)
    assert (m._merge == "both").all(), "snapshot rows differ: re-run python -m scripts.build_snapshots"
    for c in ("holes", "to_par", "alive"):
        assert m[c].eq(m[f"{c}_new"]).all(), f"{c} differs: re-run python -m scripts.build_snapshots"


def test_timing_anchors_table_exists():
    """pgasim.data.timing reads it for every anchored event; it is a committed processed table."""
    from pgasim.data.timing import ANCHORS
    assert ANCHORS.exists(), "data/processed/timing_anchors.parquet missing: python -m scripts.fit_pace"
    a = pd.read_parquet(ANCHORS)
    assert {"group", "round_leader"} <= set(a.kind)

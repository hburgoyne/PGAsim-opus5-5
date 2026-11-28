"""OWGR points average as of the week before each event (causal), per (event, player)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.http import REPO

P = REPO / "data" / "processed"
EPS = 0.02        # log(points + EPS): unranked players have points 0


def owgr_asof(rounds: pd.DataFrame) -> pd.DataFrame:
    """rounds needs event_id, player_id, start. Returns event_id, player_id, log_points for every
    (event, player) whose OWGR id is known and who has a ranking week in the 3 weeks before."""
    op = pd.read_parquet(P / "owgr_players.parquet").dropna(subset=["owgr_id"])
    op["owgr_id"] = op.owgr_id.astype("int64")
    wk = pd.read_parquet(P / "owgr_weekly.parquet")
    wk["owgr_id"] = wk.owgr_id.astype("int64")
    wk["asof"] = wk.week_end.astype("datetime64[us, UTC]")
    ev = rounds.drop_duplicates(["event_id", "player_id"])[["event_id", "player_id", "start"]]
    ev = ev.merge(op[["player_id", "owgr_id"]], on="player_id")
    ev["asof"] = (ev.start - pd.Timedelta(days=1)).astype("datetime64[us, UTC]")
    j = pd.merge_asof(ev.sort_values("asof"), wk[["owgr_id", "asof", "points_avg"]].sort_values("asof"),
                      on="asof", by="owgr_id", direction="backward", tolerance=pd.Timedelta(days=21))
    j = j.dropna(subset=["points_avg"])
    j["log_points"] = np.log(j.points_avg + EPS)
    return j[["event_id", "player_id", "log_points"]]

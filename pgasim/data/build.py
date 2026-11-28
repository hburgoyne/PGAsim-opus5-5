"""Build tidy tables from the cached raw ESPN files.

Outputs (data/processed/*.parquet):
  events   one row per event: dates, rounds, cut rule, scoring system, courses, winner
  results  one row per (event, player): final status, position, total, earnings
  rounds   one row per (event, player, round): strokes, tee time (UTC), starting hole, holes played
  holes    one row per (event, player, round, hole): strokes and par, in the order played
"""
from __future__ import annotations

import glob
from pathlib import Path

import numpy as np
import pandas as pd

from pgasim.http import RAW, REPO, read_cache

OUT = REPO / "data" / "processed"


def _to_par(s: str | None) -> int | None:
    if s is None or s == "":
        return None
    if s == "E":
        return 0
    try:
        return int(s)
    except ValueError:
        return None


def _main_competition(e: dict) -> dict | None:
    """The stroke-play competition of an event: the one with the most individual players.

    Team and match-play events (Ryder/Presidents Cup, match play, Zurich pairs) nest competitions
    differently and have no individual athletes; they are skipped (None).
    """
    flat, stack = [], list(e.get("competitions") or [])
    while stack:
        x = stack.pop()
        if isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, dict):
            flat.append(x)
    best, n_best = None, 0
    for c in flat:
        n = sum(1 for p in c.get("competitors", []) if isinstance(p, dict) and "athlete" in p)
        if n > n_best:
            best, n_best = c, n
    return best if n_best >= 10 else None


def _calendar_index(root: str = "espn") -> dict[str, dict]:
    idx = {}
    for f in sorted(glob.glob(str(RAW / root / "calendar" / "*.json.gz"))):
        season = int(Path(f).name.split(".")[0])
        for ev in read_cache(Path(f)) or []:
            idx[str(ev["id"])] = dict(ev, season=season)
    return idx


def build(league: str = "pga") -> dict[str, pd.DataFrame]:
    root = "espn" if league == "pga" else f"espn_{league}"
    cal = _calendar_index(root)
    ev_rows, res_rows, rnd_rows, hole_rows = [], [], [], []
    for eid, c in cal.items():
        lb = read_cache(RAW / root / "leaderboard" / f"{eid}.json.gz")
        sb = read_cache(RAW / root / "holes" / f"{eid}.json.gz")
        if not lb or not lb.get("events"):
            continue
        e = lb["events"][0]
        t = e.get("tournament", {})
        comp = _main_competition(e)
        if comp is None:
            continue
        courses = e.get("courses") or []
        ev_rows.append(dict(
            event_id=eid, season=c["season"], name=e.get("name"), start=c["startDate"],
            end=c["endDate"], primary=e.get("primary"), major=t.get("major"),
            status=e.get("status", {}).get("type", {}).get("name"),
            n_rounds=t.get("numberOfRounds"), cut_round=t.get("cutRound"),
            cut_score=t.get("cutScore"), cut_count=t.get("cutCount"),
            scoring=(t.get("scoringSystem") or {}).get("name"),
            playoff_type=(e.get("playoffType") or {}).get("description"),
            n_courses=len(courses), course_ids=",".join(str(x.get("id")) for x in courses),
            course_names=" | ".join(str(x.get("name")) for x in courses),
            par=courses[0].get("shotsToPar") if courses else None,
            yards=courses[0].get("totalYards") if courses else None,
            n_players=len(comp.get("competitors", [])), has_holes=sb is not None,
        ))
        for p in comp.get("competitors", []):
            if "athlete" not in p:
                continue
            st = p.get("status", {})
            res_rows.append(dict(
                event_id=eid, player_id=str(p.get("id") or p["athlete"].get("id")),
                name=p["athlete"].get("displayName"),
                amateur=p.get("amateur"), status=st.get("type", {}).get("name"),
                position=(st.get("position") or {}).get("id"),
                position_display=(st.get("position") or {}).get("displayName"),
                total=(p.get("score") or {}).get("value"),
                to_par=_to_par((p.get("score") or {}).get("displayValue")),
                earnings=p.get("earnings"), sort_order=p.get("sortOrder"),
            ))
            for r in p.get("linescores", []):
                rnd_rows.append(dict(
                    event_id=eid, player_id=str(p["id"]), round=r.get("period"),
                    lb_strokes=r.get("value"), tee_time=r.get("teeTime"),
                    is_playoff=r.get("isPlayoff"), out_score=r.get("outScore"),
                    in_score=r.get("inScore"), start_position=r.get("startPosition"),
                    current_position=r.get("currentPosition"),
                ))
        if sb is None:
            continue
        sbc = _main_competition(sb)
        for p in (sbc or {}).get("competitors", []):
            pid = str(p.get("id") or (p.get("athlete") or {}).get("id"))
            for r in p.get("linescores", []):
                for k, h in enumerate(r.get("linescores", [])):
                    # scoreType is this hole's score relative to par ("-1", "E", "+2")
                    rel = _to_par((h.get("scoreType") or {}).get("displayValue"))
                    strokes = h.get("value")
                    par = int(strokes) - rel if rel is not None and strokes is not None else None
                    hole_rows.append(dict(event_id=eid, player_id=pid, round=r.get("period"),
                                          order=k + 1, hole=h.get("period"), strokes=strokes,
                                          par=par))
    events = pd.DataFrame(ev_rows)
    events["tour"] = league
    results = pd.DataFrame(res_rows)
    rounds = pd.DataFrame(rnd_rows)
    holes = pd.DataFrame(hole_rows, columns=["event_id", "player_id", "round", "order", "hole",
                                             "strokes", "par"])
    # ESPN sometimes adds empty placeholder periods (302, 402, 501, ...): drop them
    rounds = rounds[rounds["round"].between(1, 10)]
    holes = holes[holes["round"].between(1, 10)]
    holes = fill_par(holes)
    for df in (events,):
        for col in ("start", "end"):
            df[col] = pd.to_datetime(df[col], utc=True)
    rounds["tee_time"] = pd.to_datetime(rounds["tee_time"], utc=True, errors="coerce")
    # starting hole and holes played come from the hole-by-hole data
    if len(holes):
        g = holes.groupby(["event_id", "player_id", "round"])
        agg = g.agg(start_hole=("hole", "first"), holes_played=("hole", "size"),
                    hole_strokes=("strokes", "sum")).reset_index()
        rounds = rounds.merge(agg, on=["event_id", "player_id", "round"], how="left")
    return dict(events=events, results=results, rounds=rounds, holes=holes)


def fill_par(holes: pd.DataFrame) -> pd.DataFrame:
    """ESPN labels triple bogey or worse as scoreType "OTHER" (no to-par value), so par cannot be
    derived from that hole's own record. Take the most common par of the other players on the same
    (event, round, hole), else (event, hole), and accept it only if the hole is at least 3 over it.
    At rotation (multi-course) events one round mixes courses, so the par can be another course's;
    the >= 3 guard limits that."""
    h = holes.copy()
    miss = h.par.isna() & h.strokes.notna()
    if miss.any():
        def mode(x):
            x = x.dropna()
            return x.mode().iloc[0] if len(x) else np.nan
        by_round = h.groupby(["event_id", "round", "hole"]).par.transform(mode)
        by_hole = h.groupby(["event_id", "hole"]).par.transform(mode)
        fill = by_round[miss].fillna(by_hole[miss])
        # only a plausible "OTHER" (3 or more over par); 0-stroke placeholder rows stay unscored
        fill = fill[h.loc[miss, "strokes"] - fill >= 3]
        h.loc[fill.index, "par"] = fill
    return h


def main(league: str = "pga") -> None:
    """PGA Tour tables are data/processed/<table>.parquet; other tours <table>_<league>.parquet."""
    OUT.mkdir(parents=True, exist_ok=True)
    for name, df in build(league).items():
        fn = f"{name}.parquet" if league == "pga" else f"{name}_{league}.parquet"
        df.to_parquet(OUT / fn, index=False)
        print(f"{league} {name}: {len(df):,} rows")


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "pga")

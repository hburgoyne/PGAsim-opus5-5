"""Build tidy tables from the cached raw ESPN files.

Outputs (data/processed/*.parquet):
  events   one row per event: dates, rounds, cut rule, scoring system, courses, winner
  results  one row per (event, player): final status, position, total, earnings
  rounds   one row per (event, player, round): strokes, tee time (UTC), starting hole, holes played
  holes    one row per (event, player, round, hole): strokes and par, in the order played

ESPN marks very high hole scores "OTHER" with no to-par value, so their par is not in the hole
record; `recover_par` fills it from other players' par on the same hole or from the round's
to-par (KNOWN_ISSUES #28).
"""
from __future__ import annotations

import glob
from pathlib import Path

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


MODE_SHARE = 0.9       # recover_par: share of players' par marks that must agree on a hole
MIN_OVER_PAR = 3       # an "OTHER" hole is a big number: recovered strokes - par must be >= 3


def recover_par(holes: pd.DataFrame, round_scores: pd.DataFrame) -> pd.DataFrame:
    """Fill par of holes ESPN marked "OTHER" (strokes known, no to-par value).

    For each such hole: (1) the modal par of the same (event, round, hole) over the players whose
    marks have a par, if at least MODE_SHARE of them agree; else (2) the round's strokes minus the
    round's to-par minus the par of the player's other holes in that round, if that is 3, 4 or 5
    and every other hole has a par; else it stays NaN. A recovered par is kept only if strokes -
    par >= MIN_OVER_PAR (ESPN uses "OTHER" for big numbers; anything else signals bad data).
    round_scores: event_id, player_id, round, rval (round strokes), rtopar (round to-par).
    """
    need = holes.par.isna() & holes.strokes.notna()
    if not need.any():
        return holes
    holes = holes.copy()
    known = holes[holes.par.notna()]
    key = ["event_id", "round", "hole"]
    vc = known.groupby(key).par.value_counts()
    tot = vc.groupby(level=[0, 1, 2]).sum()
    top = vc.groupby(level=[0, 1, 2]).head(1).reset_index(level=3)
    top["share"] = top["count"] / tot.reindex(top.index).to_numpy()
    mode = top.loc[top.share >= MODE_SHARE, "par"]
    na = holes[need]
    p_mode = pd.Series(mode.reindex(pd.MultiIndex.from_frame(na[key])).to_numpy(), index=na.index)
    pr = ["event_id", "player_id", "round"]
    agg = holes.groupby(pr).agg(n=("hole", "size"), npar=("par", "count"), known_par=("par", "sum"))
    x = na[pr].join(agg, on=pr).merge(round_scores, on=pr, how="left").set_index(na.index)
    p_round = (x.rval - x.rtopar - x.known_par).where((x.npar == x.n - 1) & x.rtopar.notna())
    p_round = p_round.where(p_round.isin([3, 4, 5]))
    par = p_mode.fillna(p_round)
    par = par.where(na.strokes.astype(float) - par >= MIN_OVER_PAR)
    holes.loc[na.index, "par"] = par
    return holes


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
    ev_rows, res_rows, rnd_rows, hole_rows, rs_rows = [], [], [], [], []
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
                rs_rows.append(dict(event_id=eid, player_id=pid, round=r.get("period"),
                                    rval=r.get("value"), rtopar=_to_par(r.get("displayValue"))))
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
    rs = pd.DataFrame(rs_rows, columns=["event_id", "player_id", "round", "rval", "rtopar"])
    rs = rs.drop_duplicates(["event_id", "player_id", "round"])
    missing = int((holes.par.isna() & holes.strokes.notna()).sum())
    holes = recover_par(holes, rs)
    left = int((holes.par.isna() & holes.strokes.notna()).sum())
    print(f"{league} par recovered for {missing - left:,} of {missing:,} holes without a to-par mark")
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

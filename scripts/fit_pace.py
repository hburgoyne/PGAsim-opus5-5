"""Hole-timing anchors from Kalshi market close times, and the fit of PACE / LAG (registration T1).

usage: python -m scripts.fit_pace
Writes data/processed/timing_anchors.parquet and prints PACE / LAG for pgasim/data/snapshots.py
(copied in by hand, like scripts.tune_skill) plus the test-half check.

Anchors. A Kalshi 3-ball, head-to-head (both players in the same tee group) or round-score market
("shoot under X.5", YES outcomes only: a NO can be decided mid-round) closes when its group /
player finishes, about 2-5 min after the last putt. One row per (event, player, round): the
earliest such close, kept only for players with 18 holes in that round. Kalshi closes markets in
batches, so an anchor is "staggered" (used) only if no other tee group of the event-round has an
anchor within 5 min; anchors closing more than 60 min after the round's round-leader close, or
more than 2 days after the event's last day, are invalid (closed administratively) and never
used. Round-leader markets (`KXPGAR<r>LEAD`) close some time after the last group
finishes: they are stored as one upper bound per event-round (kind "round_leader"), used to delay
(pgasim.data.timing), never to fit. Kalshi codes are mapped to ESPN through the winner market's
tournament code (KNOWN_ISSUES #4), with a date + name-token fallback for codes the winner market
does not share (e.g. THMT26, RBCO26, THOC26); every mapping must put the closes inside the ESPN
event's dates.

Fit rule (fixed by registration T1, fit half only: events starting before 2026-07-01):
  group size g = players per (round, tee time, starting hole); > 4 (shared tee across courses)
  -> the event-round's modal size <= 4; clipped to 2..3 (pgasim.data.snapshots.pace_group)
  PACE[g] = median of (close - tee) / 18 over staggered anchors in "clean" event-rounds, where a
            clean event-round has a median residual (close - tee - 18 PACE0[g]) within 60 min,
            PACE0 being the same median over all staggered fit-half anchors (excludes suspensions)
  LAG[g]  = 80th percentile of close - (tee + 18 PACE[g]) over the same anchors, whole minutes
Test-half check: share of test-half staggered anchors where the estimate tee + 18 PACE + LAG is
more than 10 min before the close (estimate early = look-ahead).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pgasim.data.snapshots import pace_group
from pgasim.data.timing import ANCHORS, FIT_END, STAGGER_MIN
from pgasim.http import REPO
from pgasim.markets.audit import _tokens, match_events
from pgasim.names import match

P = REPO / "data" / "processed"
CLEAN_MIN = 60.0
LAG_Q = 0.8
EARLY_MIN = 10.0
RL_TOL_MIN = 60.0      # a group anchor may close at most this long after the round-leader close
OLD = ({2: 14.0, 3: 16.7}, {2: 0.0, 3: 0.0})      # pre-T1 constants, for comparison only


def _share(res: pd.DataFrame, eid: str, names: list) -> float:
    """Share of Kalshi player names that match a player of the ESPN event's field."""
    if not names:
        return 0.0
    nm = pd.DataFrame({"n": names, "k": names})
    return len(match(res[res.event_id == eid], nm, kalshi_name="n", kalshi_id="k")) / len(names)


def code_map(km: pd.DataFrame, kev: pd.DataFrame, ev: pd.DataFrame, res: pd.DataFrame,
             codes: pd.Series, names: dict) -> dict:
    """Kalshi tournament code -> ESPN event id. codes: index code, value median close time;
    names: code -> Kalshi player names (to check the field). Winner-market code first; otherwise
    the ESPN event in play at the closes with the most shared name tokens, then the best field
    match (names like "The Open" are all stop words). The closes must fall inside the event's
    dates and at least half of the names must match its field."""
    wm = match_events(kev[kev.kind == "winner"], km[km.kind == "winner"], ev)
    wm["code"] = wm.event_ticker.str.split("-").str[1]
    win = dict(zip(wm.code, wm.espn_id))
    kev = kev.assign(code=kev.event_ticker.str.split("-").str[1].str.extract(r"^(.+?\d\d)(?:R\d.*)?$")[0])
    evi = ev.set_index("event_id")
    out = {}
    for code, t in codes.items():
        nms = names.get(code, [])
        eid = win.get(code)
        if eid is None:
            k = kev[kev.code == code]
            tok = set().union(set(), *[_tokens(f"{a} {b} {c}") for a, b, c in
                                       zip(k.title, k.sub_title, k.competition)])
            cand = ev[(ev.start - pd.Timedelta(days=1) <= t) & (t <= ev.end + pd.Timedelta(days=2))]
            if cand.empty:
                continue
            score = [(len(tok & _tokens(n)), _share(res, e, nms)) for e, n in zip(cand.event_id, cand.name)]
            eid = cand.event_id.iloc[max(range(len(score)), key=lambda i: score[i])]
        e = evi.loc[eid]
        if not (e.start - pd.Timedelta(days=1) <= t <= e.end + pd.Timedelta(days=2)):
            continue
        if nms and _share(res, eid, nms) < 0.5:
            print("Kalshi code not mapped (names do not match the ESPN field):", code, eid)
            continue
        out[code] = eid
    return out


def build_anchors() -> pd.DataFrame:
    km = pd.read_parquet(P / "kalshi_markets.parquet")
    kev = pd.read_parquet(P / "kalshi_events.parquet")
    ev = pd.read_parquet(P / "events.parquet")
    res = pd.read_parquet(P / "results.parquet")
    rounds = pd.read_parquet(P / "rounds.parquet")
    holes = pd.read_parquet(P / "holes.parquet")
    x = km[km.close_time.notna() & (km.kind.isin(["3ball", "h2h"]) | (
        (km.kind == "round_score") & (km.result == "yes") & km.title.str.contains(" under ")))].copy()
    tag = x.event_ticker.str.split("-").str[1].str.extract(r"^(?P<code>.+?\d\d)R(?P<round>\d)")
    x = x.join(tag).dropna(subset=["code"])
    x["round"] = x["round"].astype(int)
    x["pname"] = x.title.str.extract(r"^Will (.+?) (?:win|beat|shoot)\b")[0]
    x["opp"] = x.title.str.extract(r"^Will .+? beat (.+?) in the")[0]
    rl = km[km.kind.isin(["r1_lead", "r2_lead", "r3_lead"]) & km.close_time.notna()].copy()
    rl["code"] = rl.event_ticker.str.split("-").str[1]
    rl["round"] = rl.kind.str[1].astype(int)
    closes = pd.concat([x[["code", "close_time"]], rl[["code", "close_time"]]])
    names = pd.concat([x[["code", "pname"]], x[["code", "opp"]].rename(columns={"opp": "pname"}),
                       rl[["code", "yes_sub_title"]].rename(columns={"yes_sub_title": "pname"})])
    names = names.dropna().drop_duplicates().groupby("code").pname.agg(list).to_dict()
    cmap = code_map(km, kev, ev, res, closes.groupby("code").close_time.median(), names)
    rows = []
    for code, g in x.groupby("code"):
        eid = cmap.get(code)
        if eid is None:
            print("unmapped Kalshi code:", code, len(g), "markets")
            continue
        nm = pd.DataFrame({"n": pd.concat([g.pname, g.opp]).dropna().unique()})
        mp = match(res[res.event_id == eid], nm.assign(k=nm.n), kalshi_name="n", kalshi_id="k")
        rows.append(g.assign(event_id=eid, player_id=g.pname.map(mp), opp_id=g.opp.map(mp)))
    a = pd.concat(rows).dropna(subset=["player_id"])
    # tee group, group size and holes played per (event, player, round)
    r = rounds[rounds.event_id.isin(a.event_id.unique()) & rounds.tee_time.notna() &
               (rounds.is_playoff != True)].copy()  # noqa: E712
    r["g"] = pace_group(r)
    nh = holes[holes.event_id.isin(a.event_id.unique())].groupby(
        ["event_id", "player_id", "round"]).size().rename("n")
    r = r.join(nh, on=["event_id", "player_id", "round"])
    r = r[["event_id", "player_id", "round", "tee_time", "start_hole", "g", "n"]]
    a = a.merge(r, on=["event_id", "player_id", "round"], how="inner")
    # head-to-head: only when both players are in the same group (else it closes on the later one)
    opp = r.rename(columns={"player_id": "opp_id", "tee_time": "opp_tee", "start_hole": "opp_sh"})
    a = a.merge(opp[["event_id", "opp_id", "round", "opp_tee", "opp_sh"]],
                on=["event_id", "opp_id", "round"], how="left")
    same = (a.opp_tee == a.tee_time) & (a.opp_sh == a.start_hole)
    a = a[(a.kind != "h2h") | same]
    a = a[a.n == 18]
    a = (a.groupby(["event_id", "player_id", "round"])
          .agg(close=("close_time", "min"), source=("kind", "first"), tee=("tee_time", "first"),
               start_hole=("start_hole", "first"), g=("g", "first")).reset_index())
    # round-leader closes: one upper bound per event-round (the modal close of its markets)
    rl["event_id"] = rl.code.map(cmap)
    rl = rl.dropna(subset=["event_id"])
    rlc = rl.groupby(["event_id", "round"]).close_time.agg(lambda s: s.mode().iloc[0]).rename("close").reset_index()
    rlc = rlc.assign(kind="round_leader", source="round_leader", staggered=False, valid=True)
    # valid: a group cannot finish after the round-leader market closed (some markets were closed
    # administratively days or weeks later), nor after the event's last day + 2 days
    bound = a.join(rlc.set_index(["event_id", "round"]).close.rename("rl"), on=["event_id", "round"]).rl
    end = a.event_id.map(ev.set_index("event_id").end)
    a["valid"] = ~(a.close > bound + pd.Timedelta(minutes=RL_TOL_MIN)) & (a.close <= end + pd.Timedelta(days=2))
    # staggered: valid, and no other tee group's valid anchor within STAGGER_MIN of this one
    a["grp"] = a.tee.astype(str) + "/" + a.start_hole.astype(str)
    stag = pd.Series(False, index=a.index)
    for _, d in a[a.valid].groupby(["event_id", "round"]):
        t = (d.close - FIT_END).dt.total_seconds().to_numpy() / 60
        grp = d.grp.to_numpy()
        for i, ix in enumerate(d.index):
            near = np.abs(t - t[i]) <= STAGGER_MIN
            stag[ix] = len(set(grp[near])) == 1
    a["staggered"] = stag
    a["kind"] = "group"
    out = pd.concat([a.drop(columns="grp"), rlc], ignore_index=True)
    start = ev.set_index("event_id").start
    out["half"] = np.where(out.event_id.map(start) < FIT_END, "fit", "test")
    out["player_id"] = out.player_id.astype(object)
    return out[["event_id", "round", "player_id", "kind", "source", "close", "tee", "start_hole", "g",
                "valid", "staggered", "half"]]


def fit(a: pd.DataFrame) -> tuple[dict, dict, pd.DataFrame]:
    s = a[(a.kind == "group") & a.staggered].copy()
    s["dur"] = (s.close - s.tee).dt.total_seconds() / 60
    f = s[s.half == "fit"]
    pace0 = f.groupby("g").dur.median() / 18
    f = f.assign(res0=f.dur - 18 * f.g.map(pace0))
    clean = f.groupby(["event_id", "round"]).res0.median().abs() < CLEAN_MIN
    f = f[f.set_index(["event_id", "round"]).index.map(clean).to_numpy(bool)]
    pace = (f.groupby("g").dur.median() / 18).round(2)
    lag = f.assign(res=f.dur - 18 * f.g.map(pace)).groupby("g").res.quantile(LAG_Q).round()
    s["clean_fit"] = s.index.isin(f.index)
    return pace.to_dict(), lag.to_dict(), s


def check(s: pd.DataFrame, pace: dict, lag: dict) -> dict:
    e = s.dur - 18 * s.g.map(pace) - s.g.map(lag)
    return dict(n=len(e), median_resid=round(float(e.median()), 1),
                early10=round(float((e > EARLY_MIN).mean()), 3),
                early30=round(float((e > 30).mean()), 3), late30=round(float((e < -30).mean()), 3))


def main() -> None:
    a = build_anchors()
    a.to_parquet(ANCHORS, index=False)
    grp = a[a.kind == "group"]
    print(f"anchors: {len(grp):,} player-rounds ({(~grp.valid).sum():,} invalid, {grp.staggered.sum():,} staggered) in "
          f"{grp.event_id.nunique()} events; round-leader bounds: {(a.kind == 'round_leader').sum()}")
    print(grp.groupby(["half", "staggered"]).agg(n=("close", "size"), events=("event_id", "nunique")))
    pace, lag, s = fit(a)
    f = s[s.clean_fit]
    print(f"fit half: {len(f)} clean staggered anchors, {f.event_id.nunique()} events, "
          f"by g: {f.g.value_counts().sort_index().to_dict()}")
    print("PACE =", {int(k): float(v) for k, v in pace.items()})
    print("LAG  =", {int(k): float(v) for k, v in lag.items()})
    for name, (pc, lg) in {"T1": (pace, lag), "pre-T1": OLD}.items():
        for half in ("fit", "test"):
            h = s[s.half == half]
            print(f"{name:7s} {half}: all {check(h, pc, lg)}")
            print(f"{'':7s} {half}: by g", {int(g): check(h[h.g == g], pc, lg)["early10"] for g in (2, 3)})
    delays(a)


def delays(a: pd.DataFrame) -> None:
    """Effect of the anchors on hole_times (with the constants now in snapshots.py)."""
    from pgasim.data import timing
    from pgasim.data.snapshots import hole_times
    timing._table.cache_clear()
    rounds = pd.read_parquet(P / "rounds.parquet")
    holes = pd.read_parquet(P / "holes.parquet").dropna(subset=["strokes", "par"])
    rows = []
    for eid in a.event_id.unique():
        r, h = rounds[rounds.event_id == eid], holes[holes.event_id == eid]
        x, y = hole_times(r, h, anchors=False), hole_times(r, h)
        d = (y.done_time - x.done_time.reindex(y.index)).dt.total_seconds() / 60
        assert (d >= -1e-6).all(), eid          # delay-only
        rows += [(eid, rr, dd.min(), dd.max()) for rr, dd in d.groupby(y["round"])]
    d = pd.DataFrame(rows, columns=["event_id", "round", "min", "max"])
    print(f"anchored events: {d.event_id.nunique()}, event-rounds {len(d)}: some hole delayed "
          f"{(d['max'] > 0).sum()}, whole round delayed >= {timing.SUSPEND_H:.0f} h "
          f"{(d['min'] >= 60 * timing.SUSPEND_H).sum()}, whole round delayed by less than that "
          f"{((d['min'] > 0) & (d['min'] < 60 * timing.SUSPEND_H)).sum()}")
    sus = timing.suspect_table()
    print(f"suspect rounds (whole round delayed by the suspension rule, no on-time anchor): {len(sus)}; "
          f"from 2026-07-01: {(sus.start >= pd.Timestamp('2026-07-01', tz='UTC')).sum()}")


if __name__ == "__main__":
    main()

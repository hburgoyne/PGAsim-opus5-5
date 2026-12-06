"""Validation figures for the T1 hole-timing correction (pgasim/data/timing.py; docs/PREREGISTRATION.md
T1 and its amendments, docs/KNOWN_ISSUES.md #5). Read-only: reads the committed processed tables
(timing_anchors, rounds, holes, events, kalshi_markets), writes nothing, no network, ~20 s.

usage: python -m scripts.check_timing

Definitions. Pace estimate = hole_times(..., anchors=False); T1 estimate = hole_times(...) (pace +
anchor delays + the per-player running maximum). Estimated finish of a player-round = done_time of
its last hole. Actual finish of an anchor = its Kalshi close - POST_LAG_MIN. An anchor is "late"
when its actual finish is more than 5 min after the estimated finish (also > 15 / > 30 min).
e_r = round-leader close - pace-estimated end of the round.

Prints:
  1. staggered group anchors by half.
  2. the event-rounds with a round-leader close by class: suspended (e_r >= SUSPEND_H) with an
     on-time staggered anchor ("susp_ontime") or without ("suspect", = timing.suspect_table);
     0 < e_r < SUSPEND_H without an on-time anchor ("whole_sub2h": every hole delayed by e_r) or
     with one ("lasthour": the last estimated hour delayed); e_r <= 0 ("nonpos"). Suspended rounds
     with staggered anchors, with an on-time anchor, and with some hole delayed by less than
     SUSPEND_H in the T1 estimate ("no longer blinded"); a listing of every suspended round; the
     whole_sub2h rounds' e_r range; the hole times the whole-round rule delays beyond the
     pre-amendment last-hour rule (`lasthour_retime`, comparison only).
  3. leave-all-out: for each event-round with staggered anchors, hide ALL of that round's
     staggered anchors (other rounds' kept), re-estimate, and score the hidden anchors; by class,
     under the current rule and under the last-hour rule.
  4. leave-one-tee-group-out: for each staggered tee group (event, round, tee time, start hole),
     hide that group's anchors in that round only (every other anchor kept), re-estimate, and
     score the hidden anchors; all, by half (T1 halves: event start before / from 2026-07-01) and
     by class.
  5. settlement: Kalshi's last settlement_ts of each round's leader markets - the estimated round
     end (pace and T1), and the rounds Kalshi settled after round r+1's round-leader trading window
     opened (first tee of r+1 - engine.RL_OPEN), for R1/R2 (which have a next round-leader book)
     and for R1-R3 (R3 against R4's first tee).
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from pgasim.data import timing
from pgasim.data.snapshots import _monotone, hole_times
from pgasim.http import REPO
from pgasim.live.engine import RL_OPEN

P = REPO / "data" / "processed"
LATE_MIN = (5.0, 15.0, 30.0)
POST = pd.Timedelta(minutes=timing.POST_LAG_MIN)
SUSP = timing.SUSPEND_H * 60


def lasthour_retime(h, groups, rl, obs=None):
    """The pre-amendment rule, for comparison only: with 0 < e_r < SUSPEND_H only the round's last
    estimated hour takes e_r, whether or not the round has an on-time anchor (otherwise as
    timing.retime)."""
    out = h.done_time.copy()
    for r, hr in h.groupby("round"):
        nom = hr.done_time
        add, cut = timing._anchor_delays(hr, groups, r)
        if r in rl.index:
            end = nom.max()
            e_r = (pd.Timestamp(rl[r]) - end).total_seconds() / 60
            if e_r >= SUSP:
                add = np.maximum(add, e_r) if cut is None else \
                    np.where((nom > cut).to_numpy(), np.maximum(add, e_r), add)
            elif e_r > 0:
                add = np.where((nom >= end - timing.LAST_HOUR).to_numpy(), np.maximum(add, e_r), add)
        out[hr.index] = nom + pd.to_timedelta(add, unit="min")
    return out


def retimed(base: pd.DataFrame, groups: pd.DataFrame, rl: pd.Series, rule=None) -> pd.DataFrame:
    return _monotone(base.assign(done_time=(rule or timing.retime)(base, groups, rl)))


def finishes(h: pd.DataFrame) -> pd.Series:
    return h.groupby(["player_id", "round"]).done_time.max()


def late_min(actual, est) -> np.ndarray:
    return ((pd.to_datetime(pd.Series(list(actual)), utc=True)
             - pd.to_datetime(pd.Series(list(est)), utc=True)).dt.total_seconds() / 60).to_numpy()


def score_hidden(gg: pd.DataFrame, h: pd.DataFrame, r: int) -> np.ndarray:
    fin = finishes(h)
    est = gg.player_id.map(lambda p: fin.get((p, r), pd.NaT))
    ok = est.notna().to_numpy()
    return late_min(gg.finish[ok], est[ok])


def summ(x) -> dict:
    x = np.asarray(x, float)
    return {f">{k:.0f}": round(float(np.mean(x > k)), 3) for k in LATE_MIN} | {
        "n": len(x), "max": round(float(x.max()), 1) if len(x) else None}


def classify(e_r: float, cut) -> str:
    if np.isnan(e_r):
        return "no_rl"
    if e_r >= SUSP:
        return "susp_ontime" if cut is not None else "suspect"
    if e_r > 0:
        return "whole_sub2h" if cut is None else "lasthour"
    return "nonpos"


def settlement_table(a: pd.DataFrame) -> pd.DataFrame:
    """(event_id, round, settle) for every round-leader anchor: Kalshi round-leader markets grouped
    by (code, round), matched to the anchors' (round, modal close) exactly as scripts.fit_pace
    stored them; the match must be one-to-one."""
    km = pd.read_parquet(P / "kalshi_markets.parquet")
    rl = km[km.kind.isin(["r1_lead", "r2_lead", "r3_lead"]) & km.close_time.notna()].copy()
    rl["code"] = rl.event_ticker.str.split("-").str[1]
    rl["round"] = rl.kind.str[1].astype(int)
    k = rl.groupby(["code", "round"]).agg(close=("close_time", lambda s: s.mode().iloc[0]),
                                          settle=("settlement_ts", "max"),
                                          missing=("settlement_ts", lambda s: int(s.isna().sum()))).reset_index()
    ra = a[a.kind == "round_leader"][["event_id", "round", "close"]]
    m = ra.merge(k, on=["round", "close"], how="left")
    assert len(m) == len(ra) and m.code.notna().all() and not m.duplicated(["event_id", "round"]).any() \
        and not m.duplicated(["code", "round"]).any(), "round-leader settlement mapping is not one-to-one"
    assert (m.missing == 0).all(), "a round-leader market has no settlement_ts"
    return m[["event_id", "round", "code", "settle"]]


def main() -> None:
    t0 = time.time()
    a = pd.read_parquet(timing.ANCHORS)
    a["event_id"] = a.event_id.astype(str)
    ev = pd.read_parquet(P / "events.parquet").set_index("event_id")
    eids = sorted(a.event_id.unique())
    R = pd.read_parquet(P / "rounds.parquet", filters=[("event_id", "in", eids)])
    H = pd.read_parquet(P / "holes.parquet", filters=[("event_id", "in", eids)])
    stag = a[(a.kind == "group") & a.staggered.astype(bool)].copy()
    stag["player_id"] = stag.player_id.astype(str)
    stag["grp"] = stag.tee.astype(str) + "/" + stag.start_hole.astype(str)
    stag["finish"] = stag.close - POST
    print(f"1. staggered group anchors: {len(stag):,} ({stag.groupby('half').size().to_dict()}) "
          f"in {stag.event_id.nunique()} events")

    rows, lao, loo, extra = [], [], [], []
    for eid in eids:
        base = hole_times(R[R.event_id == eid], H[H.event_id == eid], anchors=False)
        if base.empty:
            continue
        groups, rl = timing.load_anchors(eid)
        half = "fit" if ev.start[eid] < timing.FIT_END else "test"
        full = retimed(base, groups, rl)
        delay = (full.done_time - base.done_time.reindex(full.index)).dt.total_seconds() / 60
        first_tee = R[R.event_id == eid].groupby("round").tee_time.min()
        ga = stag[stag.event_id == eid]
        cls = {}
        for r, hr in base.groupby("round"):
            gr = groups[groups["round"] == r]
            nf = hr.groupby("player_id").done_time.max()
            fin_nom = gr.player_id.map(nf)
            ok = fin_nom.notna()
            resid = late_min(gr.finish[ok], fin_nom[ok])
            _, cut = timing._anchor_delays(hr, groups, r)
            e_r = (pd.Timestamp(rl[r]) - hr.done_time.max()).total_seconds() / 60 if r in rl.index else np.nan
            cls[r] = classify(e_r, cut)
            d = delay[full["round"] == r]
            nxt = first_tee.get(r + 1)
            rows.append(dict(event_id=eid, name=ev.name[eid], round=r, half=half, e_r=e_r, cls=cls[r],
                             n_anc=int(ok.sum()), n_ontime=int((resid < timing.ONTIME_MIN).sum()),
                             min_delay=float(d.min()), share_full=float((d >= e_r - 1e-6).mean()) if e_r == e_r else np.nan,
                             end_pace=hr.done_time.max(), end_t1=full[full["round"] == r].done_time.max(),
                             next_open=(nxt - RL_OPEN) if nxt is not None and pd.notna(nxt) else pd.NaT))
        lh = retimed(base, groups, rl, lasthour_retime)
        dd = (full.done_time - lh.done_time.reindex(full.index)).dt.total_seconds() / 60
        extra += [(eid, r, int((x > 1e-6).sum())) for r, x in dd.groupby(full["round"])]
        for r, gr in ga.groupby("round"):                      # 3. leave-all-out
            g2 = groups[groups["round"] != r]
            for rule, f in (("current", None), ("lasthour", lasthour_retime)):
                lao += [dict(event_id=eid, round=r, half=half, cls=cls.get(r), rule=rule, late=x)
                        for x in score_hidden(gr, retimed(base, g2, rl, f), r)]
        for (r, _), gg in ga.groupby(["round", "grp"]):        # 4. leave-one-tee-group-out
            g2 = groups[~((groups["round"] == r) & groups.player_id.isin(set(gg.player_id)))]
            loo += [dict(event_id=eid, round=r, half=half, cls=cls.get(r), late=x)
                    for x in score_hidden(gg, retimed(base, g2, rl), r)]

    rt = pd.DataFrame(rows)
    rr = rt[rt.cls != "no_rl"].copy()
    print(f"\n2. event-rounds with a round-leader close: {len(rr)} (test half {(rr.half == 'test').sum()}); by class:")
    print(rr.groupby(["cls", "half"]).size().unstack(fill_value=0).to_string())
    s = rr[rr.cls.isin(["susp_ontime", "suspect"])]
    print(f"   suspended (e_r >= {timing.SUSPEND_H:.0f} h): {len(s)}; with staggered anchors {int((s.n_anc > 0).sum())}, "
          f"with an on-time anchor {int((s.cls == 'susp_ontime').sum())}, with some hole delayed by less than "
          f"{timing.SUSPEND_H:.0f} h (no longer blinded) {int(((s.n_anc > 0) & (s.min_delay < SUSP)).sum())}; "
          f"suspect {int((s.cls == 'suspect').sum())} (test half {int(((s.cls == 'suspect') & (s.half == 'test')).sum())})")
    lst = s.assign(e_r_h=(s.e_r / 60).round(1), min_delay_h=(s.min_delay / 60).round(1),
                   share_full=s.share_full.round(2))
    print(lst[["event_id", "name", "round", "half", "cls", "e_r_h", "n_anc", "n_ontime", "min_delay_h", "share_full"]]
          .sort_values(["cls", "event_id", "round"]).to_string(index=False))
    w = rr[rr.cls == "whole_sub2h"]
    print(f"   whole-round delay below {timing.SUSPEND_H:.0f} h: {len(w)} event-rounds, e_r {w.e_r.min():.1f}-{w.e_r.max():.1f} min "
          f"({', '.join(f'{x:.1f}' for x in sorted(w.e_r))}), test half {(w.half == 'test').sum()}, with staggered "
          f"anchors {(w.n_anc > 0).sum()}")
    ex = pd.DataFrame(extra, columns=["event_id", "round", "n"]).merge(w[["event_id", "round"]])
    print(f"   hole times the whole-round rule delays beyond the last-hour rule: {ex.n.sum():,}")

    L = pd.DataFrame(lao)
    L["group"] = np.select([L.cls.isin(["whole_sub2h", "lasthour"]), L.cls == "nonpos"], ["0<e_r<2h", "e_r<=0"], L.cls)
    print("\n3. leave-all-out (every staggered anchor of the round hidden): share late > 5 min")
    for (gc, rule), g in L.groupby(["group", "rule"]):
        byh = {h: round(float(np.mean(x.late > 5)), 3) for h, x in g.groupby("half")}
        print(f"   {gc:12s} {rule:8s} rounds {g[['event_id', 'round']].drop_duplicates().shape[0]:3d} "
              f"anchors {len(g):5d}  >5 {np.mean(g.late > 5):.3f}  by half {byh}")

    O = pd.DataFrame(loo)
    print(f"\n4. leave-one-tee-group-out: {len(O):,} anchors in {O.groupby(['event_id', 'round']).ngroups} event-rounds")
    print("   all         ", summ(O.late))
    for h_, g in O.groupby("half"):
        print(f"   {h_:12s}", summ(g.late))
    for c, g in O.groupby("cls"):
        print(f"   {c:12s}", summ(g.late))

    m = settlement_table(a).merge(rr, on=["event_id", "round"], how="left")
    lp = (m.settle - pd.to_datetime(m.end_pace, utc=True)).dt.total_seconds() / 3600
    lt = (m.settle - pd.to_datetime(m.end_t1, utc=True)).dt.total_seconds() / 3600
    after = (m.settle > pd.to_datetime(m.next_open, utc=True)).to_numpy()
    r12 = (m["round"] < 3).to_numpy()
    print(f"\n5. settlement of {len(m)} round-leader event-rounds (all mapped one-to-one):")
    print(f"   settle - pace-estimated end, h: min {lp.min():.2f}, median {lp.median():.2f}, max {lp.max():.2f}")
    print(f"   settle - T1-estimated end, h:   min {lt.min():.2f}, median {lt.median():.2f}, max {lt.max():.2f}")
    print(f"   settled after round r+1's window opened (its first tee - {RL_OPEN.total_seconds() / 3600:.0f} h): "
          f"R1/R2 {int((after & r12).sum())} of {int(r12.sum())}; R1-R3 {int(after.sum())} of {len(m)}")
    print(f"\nrun time {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()

"""Round-leader probabilities (hole-by-hole simulation) at causal snapshots, scored against the
actual leader after each round (ties shared 1/N, as Kalshi settles).

usage: python -m scripts.eval_round_leader <first_season> <last_season> [hourly]
  default: one snapshot per round, 1 h before its first tee time
  hourly : also every hourly snapshot during the round (for the market comparison)
Writes data/processed/round_leader_<first>_<last>[_hourly].parquet.
"""
from __future__ import annotations

import pickle
import sys

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.models.roundsim import PRIOR_PAR, RoundState, simulate_leader
from pgasim.models.sim import mu_field
from pgasim.models.skill import SkillParams
from scripts.eval_sim import wave_table

P = REPO / "data" / "processed"
N_SIMS = 1500
SHRINK = 300.0        # holes: shrinkage of observed per-par conditions
PARS = (3, 4, 5)


def main(first: int, last: int, hourly: bool, snaps_path=None, out_path=None, shift_min: float = 0.0) -> None:
    """snaps_path / out_path / shift_min: alternative snapshots, output and hole-time delay for the
    hole-timing robustness check (scripts/check_hole_timing.py); defaults are the normal run."""
    T = pickle.load(open(P / "hole_tables.pkl", "rb"))
    ev = pd.read_parquet(P / "events.parquet")
    ev = ev[ev.season.between(first, last)]
    snaps = pd.read_parquet(snaps_path or P / "snapshots_1h.parquet")
    snaps = snaps[snaps.event_id.isin(ev.event_id)]
    rounds = pd.read_parquet(P / "rounds.parquet")
    holes = pd.read_parquet(P / "holes.parquet")
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    sp = SkillParams()
    rng = np.random.default_rng(7)
    out = []
    for eid, e in snaps.groupby("event_id"):
        h = holes[holes.event_id == eid].dropna(subset=["par", "strokes"])
        rd = rounds[rounds.event_id == eid]
        if h.empty:
            continue
        n_rounds = int(np.ceil((e.holes + e.holes_left).max() / 18))
        pars = h.groupby("hole").par.agg(lambda x: x.mode().iloc[0]).reindex(range(1, 19))
        if pars.isna().any():
            continue
        wt = wave_table(rd)
        start = rd.set_index(["player_id", "round"]).start_hole
        first_tee = wt.groupby("round").tee_time.min()
        # actual leader after each round (cumulative to-par over players who completed it)
        h = h.assign(rel=h.strokes - h.par)
        cum = h[h["round"] <= 4].groupby(["player_id", "round"]).agg(rel=("rel", "sum"),
                                                                     n=("rel", "size"))
        # skipna=False: a player missing an earlier round must not lead on the rounds he has
        cum = cum[cum.n == 18].rel.unstack().cumsum(axis=1, skipna=False)
        r_ = rat[rat.event_id == eid].set_index("player_id")
        for target in (1, 2, 3):
            if target >= n_rounds or target not in first_tee or target not in cum:
                continue
            fin = cum[target].dropna()
            if fin.empty:
                continue
            leaders = set(fin[fin == fin.min()].index)
            t0 = first_tee[target] - pd.Timedelta(hours=1)
            times = [t0]
            if hourly:
                times += sorted(e.time[(e.time > t0) & (e.time <= first_tee[target] + pd.Timedelta(hours=11))].unique())
            for t in times:
                prev = e.time[e.time <= t]
                if prev.empty:
                    # before anyone has teed off: everyone level, nothing played
                    s = e[e.time == e.time.min()].reset_index(drop=True).assign(
                        to_par=0.0, holes=0, rnd_holes=0, rnd_to_par=0.0, alive=True)
                else:
                    s = e[e.time == prev.max()].reset_index(drop=True)
                pid = s.player_id.to_numpy()
                n = len(pid)
                pre = r_.pre.reindex(pid).fillna(sp.prior_new).to_numpy()
                w = sp.k0 + r_.pre_w.reindex(pid).fillna(0).to_numpy()
                mf = mu_field(s, pre)
                g = s.holes.to_numpy(float) * mf - s.to_par.to_numpy(float)
                skill = (pre * w + g) / (w + s.holes.to_numpy(float) / 18)
                # remaining holes by par in rounds 1..target
                rem = np.zeros((n, target, 3))
                done = s.holes.to_numpy(int)
                for i in range(n):
                    for r in range(1, target + 1):
                        played = int(np.clip(done[i] - 18 * (r - 1), 0, 18))
                        if played >= 18:
                            continue
                        sh = start.get((pid[i], r), 1)
                        sh = 1 if pd.isna(sh) else int(sh)
                        seq = [((sh - 1 + k) % 18) + 1 for k in range(18)][played:]
                        for hn in seq:
                            rem[i, r - 1, PARS.index(int(pars[hn]))] += 1
                # waves (known: R1/R2 always, later rounds once tee times are out)
                wave = -np.ones((n, target), int)
                for r in range(1, target + 1):
                    if r >= 3 and t < first_tee.get(r, t) - pd.Timedelta(hours=14):
                        continue
                    ww = wt[wt["round"] == r].set_index("player_id").wave
                    wave[:, r - 1] = ww.reindex(pid).fillna(-1).astype(int).to_numpy()
                # conditions per (round, wave, par): field's completed holes before t, shrunk to
                # the event so far (itself shrunk to the tour average by par)
                hd = h.merge(rd[["player_id", "round", "tee_time"]], on=["player_id", "round"])
                hd = hd[hd.tee_time + pd.to_timedelta(hd["order"] * 16.7 + shift_min, unit="min") <= t]
                sk = pd.Series(skill, index=pid)
                hd = hd.assign(adj=hd.rel + hd.player_id.map(sk).fillna(0) *
                               hd.par.map({3: 0.0419, 4: 0.0564, 5: 0.0713}))
                ev_par = {}
                for k, par in enumerate(PARS):
                    x = hd[hd.par == par].adj
                    ev_par[k] = (x.sum() + PRIOR_PAR[par] * SHRINK) / (len(x) + SHRINK)
                cond = np.zeros((target, 2, 3))
                wv = wt.set_index(["player_id", "round"]).wave
                for r in range(1, target + 1):
                    hr = hd[hd["round"] == r]
                    hw = [wv.get((p, r), 0) for p in hr.player_id]
                    hr = hr.assign(w=hw)
                    for wv_ in (0, 1):
                        for k, par in enumerate(PARS):
                            x = hr[(hr.w == wv_) & (hr.par == par)].adj
                            cond[r - 1, wv_, k] = (x.sum() + ev_par[k] * SHRINK) / (len(x) + SHRINK)
                state = RoundState(s.to_par.to_numpy(float), s.alive.to_numpy(bool), skill, rem,
                                   wave, cond)
                p = simulate_leader(state, T, N_SIMS, rng)
                y = np.array([1.0 / len(leaders) if q in leaders else 0.0 for q in pid])
                out.append(pd.DataFrame(dict(event_id=eid, target=target, time=t,
                                             pre_round=(t == t0), player_id=pid, p=p, y=y,
                                             alive=s.alive.to_numpy(bool),
                                             # every alive player has finished the round in the
                                             # estimated state (estimates can run ahead of the
                                             # real finish: KNOWN_ISSUES #5)
                                             round_done=bool((s.holes.to_numpy()[s.alive.to_numpy(bool)]
                                                              >= 18 * target).all()))))
        print(eid, flush=True)
    d = pd.concat(out, ignore_index=True)
    tag = f"{first}_{last}" + ("_hourly" if hourly else "")
    d.to_parquet(out_path or P / f"round_leader_{tag}.parquet", index=False)
    q = d[d.pre_round]
    ll = q.assign(l=-q.y * np.log(np.maximum(q.p, 1e-4))).groupby(["event_id", "target"]).l.sum()
    uni = q[q.alive].groupby(["event_id", "target"]).size().map(np.log)
    print("pre-round log loss by round:", ll.groupby(level=1).mean().round(3).to_dict(),
          "uniform:", uni.groupby(level=1).mean().round(3).to_dict())


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), len(sys.argv) > 3 and sys.argv[3] == "hourly")

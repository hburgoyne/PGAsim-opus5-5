"""Score B0, B1 (pre-tournament skill only) and the winner simulator on the hourly snapshots.

usage: python -m scripts.eval_sim [first_season] [last_season]
Writes data/processed/sim_<SIM_TAG>_probs_<first>_<last>.parquet (win probability per snapshot
row for each model). Defaults are the current (v2) settings; environment variables override them
for experiments: SIM_TAG (output name, default v2), SIM_LAMBDA (weight of this week's play in
skill, 1.0), SIM_VAR (skill posterior variance scale, 1.0), SIM_WAVE_SD (shared wave shock, 0 =
off), SIM_DELTA_K (shrinkage of today's observed conditions in holes, 150; 0 = off).
Uses data/processed/ratings_rounds.parquet as the pre-event ratings.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.models.baselines import b0_probs, winner_log_loss
from pgasim.models.sim import Snapshot, cut_rule, mu_field, simulate
from pgasim.models.skill import SkillParams

P = REPO / "data" / "processed"
BETA, C0 = 3.384, 4.4
N_SIMS = 2000
LAMBDA = float(os.environ.get("SIM_LAMBDA", "1.0"))     # weight of this event's play in skill
VAR_SCALE = float(os.environ.get("SIM_VAR", "1.0"))     # scale of skill posterior variance
TAG = os.environ.get("SIM_TAG", "v2")
WAVE_SD = float(os.environ.get("SIM_WAVE_SD", "0"))      # shared shock per (round, wave)
DELTA_K = float(os.environ.get("SIM_DELTA_K", "150"))    # shrinkage (holes) of today's conditions; 0 = off


def wave_table(rounds: pd.DataFrame) -> pd.DataFrame:
    """Per (player, round): tee time and wave (0 = early, 1 = late) where a round has two waves
    (largest gap between consecutive tee times >= 2 h), else 0."""
    r = rounds[(rounds.is_playoff != True) & rounds.tee_time.notna()][  # noqa: E712
        ["player_id", "round", "tee_time"]].copy()
    r["wave"] = 0
    for rd, g in r.groupby("round"):
        t = g.tee_time.sort_values()
        gaps = t.diff()
        if len(t) > 20 and gaps.max() >= pd.Timedelta(hours=2):
            r.loc[g.index, "wave"] = (g.tee_time >= t.loc[gaps.idxmax()]).astype(int)
    return r


def wave_inputs(s: pd.DataFrame, wt: pd.DataFrame, t, n_rounds: int, skill: np.ndarray,
                mf: float):
    """(wave, delta) arrays of shape (n, n_rounds) for one snapshot, using only what is known at t:
    R1/R2 tee times are published before the event, later rounds' about 14 h before they start."""
    pid = s.player_id.to_numpy()
    n = len(pid)
    wave = -np.ones((n, n_rounds), int)
    delta = np.zeros((n, n_rounds))
    idx = {p: i for i, p in enumerate(pid)}
    first_tee = wt.groupby("round").tee_time.min()
    for rd, g in wt.groupby("round"):
        if rd > n_rounds:
            continue
        if rd >= 3 and t < first_tee.get(rd, t) - pd.Timedelta(hours=14):
            continue
        for p, w in zip(g.player_id, g.wave):
            if p in idx:
                wave[idx[p], rd - 1] = w
    if DELTA_K > 0:
        mid = s[(s.rnd_holes > 0) & (s.rnd_holes < 18)]
        if len(mid):
            rc = int(mid["round"].mode().iloc[0])
            cur = s[(s["round"] == rc) & (s.rnd_holes > 0)]
            w_now = wave[:, rc - 1]
            est = {}
            for w in (0, 1):
                ii = [idx[p] for p in cur.player_id if w_now[idx[p]] == w]
                if not ii:
                    continue
                c = cur.set_index("player_id").loc[pid[ii]]
                H = c.rnd_holes.sum()
                obs = (c.rnd_to_par.sum() + (skill[ii] * c.rnd_holes.to_numpy()).sum() / 18) / H - mf
                est[w] = obs * H / (H + DELTA_K)
            for w in (0, 1):
                d = est.get(w, 0.5 * est.get(1 - w, 0.0))
                delta[w_now == w, rc - 1] = d
            if (w_now < 0).any() or len(set(w_now[w_now >= 0])) == 1:
                delta[:, rc - 1] = est.get(0, est.get(1, 0.0))
    return wave, delta


def main(first: int, last: int) -> None:
    snaps = pd.read_parquet(tagged(P / "snapshots_1h.parquet"))
    ev = pd.read_parquet(P / "events.parquet")[["event_id", "season", "name"]]
    snaps = snaps.merge(ev, on="event_id")
    snaps = snaps[snaps.season.between(first, last)]
    res = pd.read_parquet(P / "results.parquet")[["event_id", "player_id", "status"]]
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    snaps = snaps.merge(res, on=["event_id", "player_id"], how="left").merge(
        rat[["event_id", "player_id", "pre", "pre_w"]], on=["event_id", "player_id"], how="left")
    sp = SkillParams()
    snaps["pre"] = snaps.pre.fillna(sp.prior_new)
    snaps["pre_w"] = snaps.pre_w.fillna(0.0)
    W = sp.k0 + snaps.pre_w
    rng = np.random.default_rng(42)
    rounds_all = pd.read_parquet(P / "rounds.parquet")
    parts = []
    for eid, e in snaps.groupby("event_id", sort=False):
        wt = wave_table(rounds_all[rounds_all.event_id == eid])
        has_cut = e.status.eq("STATUS_CUT").any()
        rule = cut_rule(e.name.iloc[0], int(e.season.iloc[0])) if has_cut else None
        n_rounds = int(np.ceil((e.holes + e.holes_left).max() / 18))
        first_t = e.time.min()
        b1 = None
        out = []
        for t, s in e.groupby("time", sort=True):
            pre = s.pre.to_numpy()
            w = sp.k0 + s.pre_w.to_numpy()
            mf = mu_field(s, pre)
            # in-event update: strokes gained so far this week vs an average player, as
            # (holes / 18) rounds of evidence, damped by LAMBDA
            g = s.holes.to_numpy(float) * mf - s.to_par.to_numpy(float)
            r = s.holes.to_numpy(float) / 18.0
            skill = (pre * w + LAMBDA * g) / (w + LAMBDA * r)
            sd = np.sqrt(VAR_SCALE * sp.sd_round ** 2 / (w + LAMBDA * r)) if VAR_SCALE > 0 else None
            cut_made = bool(has_cut and (s.status.eq("STATUS_CUT") & ~s.alive).any())
            wv, dl = (wave_inputs(s, wt, t, n_rounds, skill, mf)
                      if (WAVE_SD > 0 or DELTA_K > 0) else (None, None))
            snap = Snapshot(s.to_par.to_numpy(float), s.holes.to_numpy(float),
                            s.alive.to_numpy(bool), skill, n_rounds, rule, cut_made,
                            mf, sd, dl, wv, WAVE_SD)
            pw = simulate(snap, N_SIMS, rng, finish=False)["win"]
            if b1 is None or t == first_t:
                start = Snapshot(np.zeros(len(s)), np.zeros(len(s)), np.ones(len(s), bool),
                                 pre, n_rounds, rule, False, 0.0,
                                 np.sqrt(VAR_SCALE * sp.sd_round ** 2 / w) if VAR_SCALE > 0 else None)
                b1 = pd.Series(simulate(start, N_SIMS, rng, finish=False)["win"],
                               index=s.player_id.to_numpy())
            out.append(pd.DataFrame(dict(event_id=eid, time=t, player_id=s.player_id.to_numpy(),
                                         sim=pw, b1=b1.reindex(s.player_id).fillna(0).to_numpy())))
        parts.append(e.merge(pd.concat(out), on=["event_id", "time", "player_id"]))
        print(eid, e.name.iloc[0], e.season.iloc[0], flush=True)
    d = pd.concat(parts, ignore_index=True)
    d["b0"] = b0_probs(d, BETA, C0)
    keep = ["event_id", "season", "time", "player_id", "alive", "won", "to_par", "holes",
            "holes_left", "pre", "b0", "b1", "sim"]
    d[keep].to_parquet(tagged(P / f"sim_{TAG}_probs_{first}_{last}.parquet"), index=False)
    print(f"lambda={LAMBDA} var={VAR_SCALE} wave_sd={WAVE_SD} delta_k={DELTA_K}")
    for (lo, hi) in [(first, min(last, 2023)), (max(first, 2024), 2026)]:
        x = d[d.season.between(lo, hi)]
        if x.empty:
            continue
        r = {m: winner_log_loss(x, x[m].to_numpy()).mean() for m in ("b0", "b1", "sim")}
        print(f"{lo}-{hi}: events={x.event_id.nunique()} " +
              " ".join(f"{k}={v:.3f}" for k, v in r.items()))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2016, int(sys.argv[2]) if len(sys.argv) > 2 else 2026)

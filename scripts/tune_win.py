"""Tune rating recency and round SD directly on pre-tournament winner log loss (dev 2016-2020).

The squared-error tuning (scripts/tune_skill.py) weights every player equally; winner markets
depend on the top of the field. Here each candidate parameter set is scored by simulating every
dev event from its start (pre-tournament field, no scores) and taking -log p(winner).

usage: python -m scripts.tune_win
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from pgasim.http import REPO
from pgasim.models.owgr import owgr_asof
from pgasim.models.sim import Snapshot, cut_rule, simulate
from pgasim.models.skill import SkillParams, all_tour_rounds, run_ratings

P = REPO / "data" / "processed"


def main() -> None:
    r = all_tour_rounds()
    r = r[r.season <= 2020]
    ow = owgr_asof(r)
    ev = pd.read_parquet(P / "events.parquet")
    res = pd.read_parquet(P / "results.parquet")
    ev = ev[ev.season.between(2016, 2020) & (ev.scoring == "Medal")]
    fields = {}
    for _, e in ev.iterrows():
        rs = res[res.event_id == e.event_id]
        if rs.position_display.eq("1").sum() != 1 or len(rs) < 30:
            continue
        fields[e.event_id] = (rs.player_id.to_numpy(), rs.position_display.eq("1").to_numpy(),
                              cut_rule(e["name"], int(e.season)) if rs.status.eq("STATUS_CUT").any() else None)
    base = SkillParams()

    def loss(x):
        p = SkillParams(tau_days=float(np.exp(x[0])), k0=base.k0, prior_new=base.prior_new,
                        sd_round=float(x[2]), weight_cap=float(np.exp(x[1])),
                        prior_by_tour=base.prior_by_tour, owgr_a=base.owgr_a, owgr_b=base.owgr_b)
        rat = run_ratings(r, p, ow)
        rat = rat[rat.tour == "pga"].drop_duplicates(["event_id", "player_id"]).set_index(
            ["event_id", "player_id"])
        rng = np.random.default_rng(0)
        out = []
        for eid, (pid, won, rule) in fields.items():
            idx = pd.MultiIndex.from_arrays([np.repeat(eid, len(pid)), pid])
            pre = rat.pre.reindex(idx).fillna(p.prior_new).to_numpy()
            w = p.k0 + rat.pre_w.reindex(idx).fillna(0).to_numpy()
            n = len(pid)
            s = Snapshot(np.zeros(n), np.zeros(n), np.ones(n, bool), pre, 4, rule, False, 0.0,
                         np.sqrt(p.sd_round ** 2 / w))
            q = simulate(s, 1500, rng, sd_round=p.sd_round, finish=False)["win"]
            q = np.maximum(q, 1e-4)
            q = q / q.sum()
            out.append(-np.log(q[won][0]))
        v = float(np.mean(out))
        print(json.dumps([round(float(t), 3) for t in x]), round(v, 5), flush=True)
        return v
    x0 = [np.log(base.tau_days), np.log(base.weight_cap), base.sd_round]
    res_ = minimize(loss, x0, method="Nelder-Mead", options=dict(maxiter=50, xatol=0.02, fatol=2e-4))
    print("best", res_.x.tolist(), res_.fun)


if __name__ == "__main__":
    main()

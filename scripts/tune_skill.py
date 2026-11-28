"""Tune the skill-rating parameters on dev seasons (2012-2020): squared error of PGA Tour
round strokes gained vs the pre-event rating, with ratings built from all tours' rounds.

usage: python -m scripts.tune_skill
"""
from __future__ import annotations

import json

import numpy as np
from scipy.optimize import minimize

from pgasim.models.owgr import owgr_asof
from pgasim.models.skill import SkillParams, all_tour_rounds, run_ratings

TOURS = ("pga", "eur", "ntw", "liv")


def params_from(x) -> SkillParams:
    return SkillParams(tau_days=float(np.exp(x[0])), k0=float(np.exp(x[1])),
                       prior_new=float(x[2]), weight_cap=float(np.exp(x[3])),
                       prior_by_tour=dict(zip(TOURS, map(float, x[4:8]))),
                       owgr_a=float(x[8]), owgr_b=float(x[9]))


def main() -> None:
    r = all_tour_rounds()
    r = r[r.season <= 2020]
    ow = owgr_asof(r)

    def loss(x):
        p = params_from(x)
        d = run_ratings(r, p, ow)
        d = d[(d.tour == "pga") & (d.season >= 2012)]
        v = float(((d.sg - d.pre) ** 2).mean())
        print(json.dumps([round(float(t), 3) for t in x]), round(v, 5), flush=True)
        return v
    # start: best point of the previous (no-OWGR) tuning run + a rough OWGR prior
    x0 = [6.093, 0.028, -1.718, 3.813, -1.894, -1.598, -0.821, 0.004, -0.405, 0.476]
    res = minimize(loss, x0, method="Nelder-Mead", options=dict(maxiter=90, xatol=0.02, fatol=1e-4))
    p = params_from(res.x)
    print("best", json.dumps(dict(tau_days=p.tau_days, k0=p.k0, weight_cap=p.weight_cap,
                                  prior_by_tour=p.prior_by_tour, owgr_a=p.owgr_a,
                                  owgr_b=p.owgr_b)), res.fun)


if __name__ == "__main__":
    main()

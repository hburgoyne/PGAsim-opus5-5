"""Tune the skill-rating parameters on dev seasons (2012-2020) by squared error of next-round
strokes gained vs the pre-event rating. usage: python -m scripts.tune_skill"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from pgasim.http import REPO
from pgasim.models.skill import SkillParams, run_ratings, valid_rounds

P = REPO / "data" / "processed"


def main() -> None:
    r = valid_rounds(pd.read_parquet(P / "rounds.parquet"), pd.read_parquet(P / "events.parquet"))
    r = r[r.season <= 2020]

    def loss(x):
        p = SkillParams(tau_days=float(np.exp(x[0])), k0=float(np.exp(x[1])),
                        prior_new=float(x[2]), weight_cap=float(np.exp(x[3])))
        d = run_ratings(r, p)
        d = d[d.season >= 2012]
        v = float(((d.sg - d.pre) ** 2).mean())
        print(json.dumps({k: round(getattr(p, k), 3) for k in
                          ("tau_days", "k0", "prior_new", "weight_cap")}), round(v, 5), flush=True)
        return v
    x0 = [np.log(2160), np.log(3.2), -2.7, np.log(39)]
    res = minimize(loss, x0, method="Nelder-Mead",
                   options=dict(maxiter=60, xatol=0.02, fatol=1e-4,
                                initial_simplex=None))
    print("best", res.x, res.fun)


if __name__ == "__main__":
    main()

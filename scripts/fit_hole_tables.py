"""Fit the hole-score tables (pgasim/models/holes.py) on ESPN 2016-2023 PGA Tour holes.

For every hole: m = field mean on that hole in that round (others' scores) + slope[par] x
(field's mean rating - player's pre-event rating): ratings are strokes gained, so a better player
has a lower expected score (the same sign as pgasim/models/roundsim.py). Also prints the tour
prior per hole for a skill-0 player (PRIOR_PAR in roundsim.py). Needs holes.parquet and ratings_rounds.parquet.

usage: python -m scripts.fit_hole_tables      -> data/processed/hole_tables.pkl
"""
from __future__ import annotations

import pickle

import numpy as np
import pandas as pd

from pgasim.http import REPO
from pgasim.models.holes import fit_tables

P = REPO / "data" / "processed"


def main() -> None:
    h = pd.read_parquet(P / "holes.parquet").merge(pd.read_parquet(P / "events.parquet")[["event_id", "season"]])
    h = h[h.season.between(2016, 2023) & h.par.between(3, 5)].dropna(subset=["strokes"]).copy()
    h["rel"] = h.strokes - h.par
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    h = h.merge(rat[["event_id", "player_id", "pre"]], on=["event_id", "player_id"])
    g = h.groupby(["event_id", "round", "hole"])
    n = g.rel.transform("size")
    h = h[n > 10]
    g = h.groupby(["event_id", "round", "hole"])
    n = g.rel.transform("size")
    h["fm"] = (g.rel.transform("sum") - h.rel) / (n - 1)
    h["ds"] = (g.pre.transform("sum") - h.pre) / (n - 1) - h.pre
    T = fit_tables(h.dropna(subset=["fm", "ds"]))
    # check: a skill gap must be transmitted ~1:1 to expected score (E[score | m] vs m)
    from pgasim.models.holes import SLOPE, SCORES
    for par, c in T.centers.items():
        ev_ = T.probs[par] @ SCORES
        slope = np.polyfit(c[(c > -0.6) & (c < 0.6)], ev_[(c > -0.6) & (c < 0.6)], 1)[0]
        print(f"par {par}: d E[score] / d m = {slope:.3f} (bins within +-0.6)")
    adj = h.rel + h.pre * h.par.map(SLOPE)
    print("PRIOR_PAR (skill-0 player, 2016-2023):", adj.groupby(h.par).mean().round(3).to_dict())
    pickle.dump(T, open(P / "hole_tables.pkl", "wb"))
    print("hole tables:", {k: len(v) for k, v in T.centers.items()}, "bins per par")


if __name__ == "__main__":
    main()

"""Fit the hole-score tables (pgasim/models/holes.py) on ESPN 2016-2023 PGA Tour holes.

For every hole: m = field mean on that hole in that round (others' scores) + slope[par] x
(player's pre-event rating - field's mean rating). Needs holes.parquet and ratings_rounds.parquet.

usage: python -m scripts.fit_hole_tables      -> data/processed/hole_tables.pkl
"""
from __future__ import annotations

import pickle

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
    h["ds"] = h.pre - (g.pre.transform("sum") - h.pre) / (n - 1)
    T = fit_tables(h.dropna(subset=["fm", "ds"]))
    pickle.dump(T, open(P / "hole_tables.pkl", "wb"))
    print("hole tables:", {k: len(v) for k, v in T.centers.items()}, "bins per par")


if __name__ == "__main__":
    main()

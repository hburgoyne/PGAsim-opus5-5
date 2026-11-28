"""Hole-level scoring model: the distribution of a hole score (relative to par) given the
player's expected score on that hole.

Fitted on ESPN 2016-2023 holes. A player's expected score on a hole is
    m = field mean on that hole (that round, others' scores) + slope[par] * (field skill - skill)
with slope (per stroke of round-level skill) 0.042 / 0.056 / 0.071 for par 3 / 4 / 5 (sums to
about 1 per round, the rating scale). Given m, the score distribution over -2 (eagle or better)
.. +3 (triple or worse) is read from an empirical table by par and m bin (actual scores
are placed at their realised mean score, so E[score | m] = m and a skill gap is transmitted in
full). Holes within a round are close to independent: per-hole SDs 0.61 / 0.65 /
0.73 give a simulated round SD close to the round-level model's 2.8.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SLOPE = {3: 0.0419, 4: 0.0564, 5: 0.0713}
SCORES = np.arange(-2, 4)            # -2 .. +3 relative to par (clipped)
BINS = np.linspace(-1.0, 1.0, 41)    # expected-score bins (relative to par)


@dataclass
class HoleTables:
    centers: dict      # par -> bin centres (len B)
    probs: dict        # par -> (B, 6) probabilities over SCORES

    def dist(self, par: int, m: np.ndarray) -> np.ndarray:
        """(len(m), 6) score probabilities for predicted scores m (linear interpolation between
        bins). Bins sit at their realised mean score, so the mean of the distribution is m."""
        c, p = self.centers[par], self.probs[par]
        i = np.clip(np.searchsorted(c, m) - 1, 0, len(c) - 2)
        w = np.clip((m - c[i]) / (c[i + 1] - c[i]), 0, 1)[:, None]
        q = (1 - w) * p[i] + w * p[i + 1]
        return q / q.sum(1, keepdims=True)


def fit_tables(h: pd.DataFrame) -> HoleTables:
    """h: holes with par, rel (strokes - par), fm (field mean, excluding self), ds (field skill
    minus skill; ratings are strokes gained, so better players get a lower m)."""
    centers, probs = {}, {}
    for par, d in h.groupby("par"):
        m = d.fm + SLOPE[int(par)] * d.ds
        b = np.digitize(m, BINS)
        rel = d.rel.clip(-2, 3).astype(int) + 2
        tab = np.zeros((len(BINS) + 1, 6))
        np.add.at(tab, (b, rel), 1)
        # each bin is placed at its realised mean score, not its mean predicted m: the leave-one-out
        # field mean in m is noisy (realised scores move only ~0.8 per unit of it), so bins indexed
        # by predicted m under-passed a skill gap (~0.85 per stroke); at the realised mean,
        # E[score | m] = m and a rating gap is passed on in full
        clipped = d.rel.clip(-2, 3)
        cen = np.array([clipped[b == k].mean() if (b == k).sum() else np.nan for k in range(len(BINS) + 1)])
        ok = tab.sum(1) >= 200
        tab, cen = tab[ok] + 0.5, cen[ok]        # light smoothing
        o = np.argsort(cen, kind="stable")       # sparse extreme bins can be out of order
        tab, cen = tab[o], cen[o]
        centers[int(par)], probs[int(par)] = cen, tab / tab.sum(1, keepdims=True)
    return HoleTables(centers, probs)


def sample(tables: HoleTables, par: np.ndarray, m: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Hole scores (relative to par) for expected scores m, using uniforms u (same shape)."""
    out = np.zeros(m.shape)
    for pv in (3, 4, 5):
        sel = par == pv
        if not sel.any():
            continue
        q = tables.dist(pv, m[sel].ravel())
        cdf = np.cumsum(q, axis=1)
        k = (u[sel].ravel()[:, None] > cdf).sum(1)
        out[sel] = SCORES[np.minimum(k, 5)]
    return out

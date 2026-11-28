"""Hole-by-hole simulation to the end of a given round, for round-leader markets.

For every alive player the remaining holes up to the end of round `target` are drawn from the
empirical hole-score tables (pgasim.models.holes) with
    m = cond[par, round, wave] - slope[par] * skill
where cond is a skill-0 player's expected score on a hole of that par in that round and wave
(field scores adjusted by + slope x skill, the same convention as PRIOR_PAR):
estimated from the field's completed holes (causal), shrunk to a prior, plus a shared random
wave shock in each simulation. The leader after round `target` (cumulative to-par) wins; ties
pay 1/N, as Kalshi's round-leader markets settle.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from pgasim.models.holes import SLOPE, HoleTables, sample

# expected to-par per hole of a skill-0 player (rel + slope x rating), 2016-2023: printed by
# python -m scripts.fit_hole_tables (the raw tour average was used before, inconsistent with cond)
PRIOR_PAR = {3: 0.115, 4: 0.110, 5: -0.260}


@dataclass
class RoundState:
    to_par: np.ndarray              # cumulative to-par now
    alive: np.ndarray               # bool
    skill: np.ndarray               # strokes gained per round (vs average player)
    # remaining holes per player up to the end of the target round, by round and par:
    # rem[i, r, k] = holes of par (3, 4, 5)[k] left for player i in round r (0-based rounds)
    rem: np.ndarray
    wave: np.ndarray                # (n, R) wave id 0/1, -1 if unknown
    cond: np.ndarray                # (R, 2, 3) expected to-par per hole of a skill-0 player
    wave_sd: float = 0.6            # shared shock per (round, wave), strokes per 18 holes


def simulate_leader(s: RoundState, tables: HoleTables, n_sims: int = 2000,
                    rng: np.random.Generator | None = None) -> np.ndarray:
    """Expected Kalshi payout (probability of leading, ties shared 1/N) per player."""
    rng = rng or np.random.default_rng(0)
    n, R, _ = s.rem.shape
    total = np.tile(np.where(s.alive, s.to_par, np.inf), (n_sims, 1)).astype(float)
    shock = s.wave_sd / 18.0 * rng.standard_normal((n_sims, R, 2))
    for r in range(R):
        w = np.clip(s.wave[:, r], 0, 1)
        known = s.wave[:, r] >= 0
        for k, par in enumerate((3, 4, 5)):
            cnt = s.rem[:, r, k].astype(int)
            if cnt.max() == 0:
                continue
            # cond is a skill-0 player's expectation (estimated from rel + slope x skill), so the
            # player's own expectation is cond - slope x skill (adding slope x field skill here
            # counted the field twice: about +1 stroke per round for everyone with holes left)
            base = s.cond[r, w, k] - SLOPE[par] * s.skill                      # (n,)
            sh = np.where(known[None, :], shock[:, r, :][:, w], 0.0)          # (sims, n)
            for j in range(cnt.max()):
                act = (cnt > j) & s.alive
                if not act.any():
                    continue
                m = np.broadcast_to(base[act] + sh[:, act], (n_sims, act.sum()))
                u = rng.random(m.shape)
                pv = np.full(m.shape, par)
                total[:, act] += sample(tables, pv, m, u)
    best = total.min(axis=1, keepdims=True)
    tied = (total == best) & np.isfinite(total)
    share = tied / tied.sum(axis=1, keepdims=True)
    return share.mean(axis=0)

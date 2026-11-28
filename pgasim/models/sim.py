"""Monte Carlo of the rest of a tournament from a snapshot (v0: round-level Gaussian).

For every alive player: remaining strokes to par over his remaining holes ~
Normal(h * mu_i, h * sd_hole^2), with mu_i = course scoring per hole for an average tour player
(estimated from the event so far, shrunk to a prior) minus skill_i / 18. Totals are rounded to
whole strokes so ties happen. If the cut has not been made, totals through the cut round are
simulated first, the cut (top N and ties) applied, and only survivors continue. Ties for first
are broken uniformly at random (playoff).

Not yet modelled (v1+): wave / weather correlation, in-event skill updating, hole-by-hole
distributions, front/back nine difficulty, withdrawals.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SD_ROUND = 2.8
PRIOR_HOLE = 0.0          # to-par per hole of an average tour player, prior
PRIOR_HOLES = 1500.0      # prior strength, in holes


def cut_rule(name: str, season: int) -> tuple[int, int] | None:
    """(top N and ties, rounds before the cut) for events with a 36-hole cut, else None."""
    n = str(name).lower()
    if "masters" in n:
        return (50, 2) if season >= 2020 else (50, 2)   # pre-2020 "within 10" ignored
    if "u.s. open" in n or "us open" in n:
        return (60, 2)
    if "open championship" in n or n.strip() in ("the open",) or "pga championship" in n:
        return (70, 2)
    return (70, 2) if season < 2020 else (65, 2)


@dataclass
class Snapshot:
    to_par: np.ndarray        # current to-par
    holes_done: np.ndarray    # holes completed
    alive: np.ndarray         # bool
    skill: np.ndarray         # strokes gained per round
    n_rounds: int
    cut: tuple[int, int] | None
    cut_made: bool            # whether the cut is already applied (alive reflects it)
    mu_field: float           # expected to-par per hole of an average tour player
    skill_sd: np.ndarray | None = None   # posterior SD of skill (drawn once per sim)


def simulate(s: Snapshot, n_sims: int = 4000, rng: np.random.Generator | None = None,
             sd_round: float = SD_ROUND, finish: bool = True) -> dict[str, np.ndarray]:
    """Win (and with finish=True also top 5/10/20, make cut) probabilities per player."""
    rng = rng or np.random.default_rng(0)
    sd_h = sd_round / np.sqrt(18.0)
    a = s.alive
    n = len(a)
    skill = s.skill
    if s.skill_sd is not None:
        # skill uncertainty is shared by all of a player's remaining holes in a simulation
        skill = skill + s.skill_sd * rng.standard_normal((n_sims, n))
    mu = s.mu_field - skill / 18.0
    total = np.tile(np.where(a, s.to_par, np.inf), (n_sims, 1)).astype(float)
    in_ = np.tile(a, (n_sims, 1))
    done = s.holes_done.astype(float)

    def play(until_holes: float, active: np.ndarray):
        h = np.clip(until_holes - done, 0, None)
        z = rng.standard_normal((n_sims, n))
        add = np.rint(h * mu + np.sqrt(h) * sd_h * z)
        return np.where(active, add, 0.0), h

    if s.cut is not None and not s.cut_made:
        N, cr = s.cut
        add, h = play(18.0 * cr, in_)
        total = total + add
        line = np.sort(np.where(in_, total, np.inf), axis=1)[:, min(N, n) - 1:min(N, n)]
        in_ = in_ & (total <= line)
        done_now = np.maximum(done, 18.0 * cr)
    else:
        done_now = done
    h = np.clip(18.0 * s.n_rounds - done_now, 0, None)
    m2, sd2 = h * mu, np.sqrt(h) * sd_h
    z = rng.standard_normal((n_sims, n))
    base = np.where(in_, total, np.inf)                 # score before the final stage
    total = np.where(in_, total + np.rint(m2 + sd2 * z), np.inf)
    # --- smoothed win probability (conditional Monte Carlo): for each sim, integrate player i's
    # own final-stage score analytically against the best simulated score of the others.
    order = np.argsort(total, axis=1)
    first = np.take_along_axis(total, order[:, :1], 1)
    second = np.take_along_axis(total, order[:, 1:2], 1) if n > 1 else np.full_like(first, np.inf)
    is_first = np.zeros_like(in_)
    np.put_along_axis(is_first, order[:, :1], True, 1)
    m_oth = np.where(is_first, second, first)           # best score among the others
    k_oth = (total == m_oth).sum(axis=1, keepdims=True) - (total == m_oth)   # others tied there
    need = m_oth - base                                 # final-stage score needed to tie
    from scipy.special import ndtr
    with np.errstate(invalid="ignore"):
        zs = np.where(sd2 > 0, sd2, 1e-9)
        lo = ndtr((need - 0.5 - m2) / zs)               # P(round(Y) <= need - 1): outright win
        eq = ndtr((need + 0.5 - m2) / zs) - lo          # P(round(Y) == need): playoff
    pw = np.where(in_ & np.isfinite(need), lo + eq / (1.0 + np.maximum(k_oth, 0)), 0.0)
    pw = np.where(np.isfinite(m_oth), pw, in_.astype(float))   # sole survivor
    win = pw.mean(axis=0)
    win = win / win.sum() if win.sum() > 0 else win
    out = {"win": win, "make_cut": in_.mean(axis=0)}
    if finish:
        # position including ties = 1 + number of players strictly better
        srt = np.sort(total, axis=1)
        pos = 1 + np.stack([np.searchsorted(srt[i], total[i], side="left")
                            for i in range(n_sims)])
        for k in (5, 10, 20):
            out[f"top{k}"] = ((pos <= k) & in_).mean(axis=0)
    return out


def mu_field(state: pd.DataFrame, skill: np.ndarray) -> float:
    """Expected to-par per hole for an average tour player, from this event's holes so far."""
    holes = np.nan_to_num(state.holes.to_numpy(float))
    tp = np.nan_to_num(state.to_par.to_numpy(float))
    skill = np.nan_to_num(skill)
    # players' observed to-par per hole = mu_field - skill/18  =>  mu_field estimate
    m = (tp.sum() + (skill * holes).sum() / 18.0 + PRIOR_HOLE * PRIOR_HOLES) / (holes.sum() + PRIOR_HOLES)
    return float(m)

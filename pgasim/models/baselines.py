"""Simple baselines on the hourly snapshot table, and the agreed winner metric.

B0 (current leaderboard): P(win) proportional to exp(-beta * behind / sqrt(holes_left + c)) over
alive players, where behind = strokes behind the best alive score. Players who have played fewer
holes are compared on raw to-par, which is what a leaderboard shows. Fitted by log loss.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize

FLOOR = 1e-4


def b0_probs(df: pd.DataFrame, beta: float, c: float) -> np.ndarray:
    """Win probability for each row of a snapshot table (groups = event_id, time)."""
    alive_par = df.to_par.where(df.alive, np.inf)
    best = alive_par.groupby([df.event_id, df.time]).transform("min")
    behind = df.to_par - best.where(np.isfinite(best), 0)
    z = -beta * behind / np.sqrt(df.holes_left + c)
    z = np.where(df.alive, z, -np.inf)
    zmax = pd.Series(z, index=df.index).groupby([df.event_id, df.time]).transform("max")
    w = np.exp(z - zmax)
    return (w / pd.Series(w, index=df.index).groupby([df.event_id, df.time]).transform("sum")).to_numpy()


def floor_renorm(p: np.ndarray, groups: list, floor: float = FLOOR, alive=None) -> np.ndarray:
    p = np.asarray(p, float).copy()
    if alive is not None:
        p = np.where(alive, np.maximum(p, floor), 0.0)
    else:
        p = np.maximum(p, floor)
    s = pd.Series(p).groupby([np.asarray(g) for g in groups]).transform("sum").to_numpy()
    return p / s


def winner_log_loss(df: pd.DataFrame, p: np.ndarray, floor: float = FLOOR) -> pd.Series:
    """Time-averaged winner log loss per event: mean over snapshots of -log p(winner), each
    snapshot equal; the overall metric is the mean of this over events."""
    q = floor_renorm(p, [df.event_id.to_numpy(), df.time.to_numpy()], floor, df.alive.to_numpy())
    w = df.won.to_numpy() & df.alive.to_numpy()
    s = pd.DataFrame(dict(event_id=df.event_id.to_numpy(), time=df.time.to_numpy(),
                          ll=np.where(w, -np.log(np.where(w, q, 1.0)), 0.0), w=w))
    per_snap = s.groupby(["event_id", "time"]).agg(ll=("ll", "sum"), has=("w", "any"))
    per_snap = per_snap[per_snap.has]
    return per_snap.groupby("event_id").ll.mean()


def fit_b0(df: pd.DataFrame) -> tuple[float, float]:
    def loss(x):
        beta, c = np.exp(x)
        return winner_log_loss(df, b0_probs(df, beta, c)).mean()
    r = minimize(loss, x0=np.log([2.0, 4.0]), method="Nelder-Mead",
                 options=dict(xatol=1e-3, fatol=1e-4, maxiter=200))
    return tuple(np.exp(r.x))

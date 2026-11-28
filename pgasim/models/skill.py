"""Causal player skill ratings (strokes gained per round vs an average PGA Tour field).

Events are processed in date order. For each event:
  1. every player's *pre-event* rating is read from his history (exponentially time-decayed mean
     of past strokes gained, shrunk to a prior),
  2. each round's difficulty is estimated from that round's scores and the players' pre-event
     ratings:  difficulty = mean(strokes + rating) over the players in the round,
  3. strokes gained of each round = difficulty - strokes, appended to the players' histories.
So a rating never uses a round played at or after the event it is used for.

Ratings are "strokes better than an average tour player per round". Multi-course events share
one difficulty per round (course per player-round is not in ESPN), which adds noise there.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class SkillParams:
    # tuned on 2012-2020 by scripts/tune_skill.py (squared error of next-round strokes gained),
    # with the scale anchored so the average active player is 0
    tau_days: float = 590.0      # e-folding time of the decay of old rounds
    k0: float = 3.5              # prior strength, in (decayed) rounds
    prior_new: float = -1.18     # prior mean without history, vs the average active player = 0
    sd_round: float = 2.8        # round-to-round SD, used for the simulation
    weight_cap: float = 41.7     # cap on effective rounds (keeps ratings responsive)


@dataclass
class _Hist:
    s: float = 0.0               # decayed sum of strokes gained
    w: float = 0.0               # decayed number of rounds
    t: float = 0.0               # day of the last update
    n: int = 0                   # raw number of rounds
    ss: float = 0.0              # decayed sum of squared residuals vs the rating at the time


def valid_rounds(rounds: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Complete stroke-play rounds with a date (day index) for each."""
    ev = events[events.scoring == "Medal"][["event_id", "start", "season", "n_rounds"]]
    r = rounds.merge(ev, on="event_id")
    ok = (r.is_playoff != True) & r.lb_strokes.between(55, 95) & (r["round"] <= 5)  # noqa: E712
    ok &= r.holes_played.isna() | (r.holes_played == 18)
    r = r[ok].copy()
    r["day"] = (r.start - pd.Timestamp("2000-01-01", tz="UTC")).dt.days + r["round"] - 1
    return r[["event_id", "season", "start", "player_id", "round", "lb_strokes", "day"]]


@dataclass
class Ratings:
    params: SkillParams = field(default_factory=SkillParams)
    hist: dict = field(default_factory=dict)

    def rating(self, pid: str, day: float) -> tuple[float, float, int]:
        """(mean, effective rounds, raw rounds) as of `day`, before anything on `day`."""
        p = self.params
        h = self.hist.get(pid)
        if h is None:
            return p.prior_new, 0.0, 0
        d = np.exp(-(day - h.t) / p.tau_days)
        s, w = h.s * d, h.w * d
        return (p.k0 * p.prior_new + s) / (p.k0 + w), w, h.n

    def active_mean(self, day: float, window: float = 365.0) -> float:
        """Mean rating of players with a round in the past `window` days (0 if none)."""
        vals = [self.rating(p, day)[0] for p, h in self.hist.items()
                if day - h.t <= window and h.n >= 10]
        return float(np.mean(vals)) if vals else 0.0

    def update(self, pid: str, day: float, sg: float, pre: float) -> None:
        p = self.params
        h = self.hist.setdefault(pid, _Hist(t=day))
        d = np.exp(-(day - h.t) / p.tau_days)
        h.s, h.w, h.ss = h.s * d, h.w * d, h.ss * d
        if h.w > p.weight_cap:            # keep the effective sample bounded
            f = p.weight_cap / h.w
            h.s, h.w, h.ss = h.s * f, h.w * f, h.ss * f
        h.s += sg
        h.w += 1.0
        h.ss += (sg - pre) ** 2
        h.t = day
        h.n += 1


def run_ratings(r: pd.DataFrame, params: SkillParams | None = None) -> pd.DataFrame:
    """Process all events in date order. Returns one row per (event, player, round) with the
    pre-event rating and the round's strokes gained."""
    R = Ratings(params or SkillParams())
    out = []
    for eid, g in r.sort_values(["start", "event_id"]).groupby(["start", "event_id"], sort=False):
        day0 = g.day.min()
        pids = g.player_id.unique()
        pre = {p: R.rating(p, day0) for p in pids}
        g = g.assign(pre=g.player_id.map(lambda p: pre[p][0]),
                     pre_w=g.player_id.map(lambda p: pre[p][1]),
                     pre_n=g.player_id.map(lambda p: pre[p][2]))
        # round difficulty from scores + pre-event ratings, weighting reliable ratings more
        wt = g.pre_w / (g.pre_w + R.params.k0)
        wt = wt.where(wt > 0, 0.05)
        diff = (g.lb_strokes + g.pre).mul(wt).groupby(g["round"]).sum() / wt.groupby(g["round"]).sum()
        # anchor the scale: the average player active in the past year is 0 (without this the
        # level drifts towards the newcomer prior, since the field defines its own difficulty)
        diff = diff - R.active_mean(day0)
        g = g.assign(difficulty=g["round"].map(diff))
        g = g.assign(sg=g.difficulty - g.lb_strokes)
        for pid, day, sg, p in zip(g.player_id, g.day, g.sg, g.pre):
            R.update(pid, day, sg, p)
        out.append(g)
    return pd.concat(out, ignore_index=True)


def pre_event_ratings(rated: pd.DataFrame) -> pd.DataFrame:
    """One row per (event, player): the rating used for that event."""
    return rated.drop_duplicates(["event_id", "player_id"])[
        ["event_id", "season", "start", "player_id", "pre", "pre_w", "pre_n"]]

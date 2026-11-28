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
    # tuned on 2012-2020 by scripts/tune_skill.py (squared error of PGA Tour round strokes
    # gained), ratings built from all four tours, scale anchored (average active player = 0)
    tau_days: float = 417.0      # e-folding time of the decay of old rounds
    k0: float = 1.03             # prior strength, in (decayed) rounds
    prior_new: float = -1.18     # prior mean without history, vs the average active player = 0
    sd_round: float = 2.8        # round-to-round SD, used for the simulation
    weight_cap: float = 46.8     # cap on effective rounds (keeps ratings responsive)
    # prior for a debutant by the tour of his first round (None: use prior_new for every tour)
    prior_by_tour: dict | None = field(default_factory=lambda: {
        "pga": -1.956, "eur": -1.380, "ntw": -1.134, "liv": 0.004})
    # prior from the world ranking where known: owgr_a + owgr_b * log(points + 0.02)
    owgr_a: float | None = -0.339
    owgr_b: float = 0.227


@dataclass
class _Hist:
    s: float = 0.0               # decayed sum of strokes gained
    w: float = 0.0               # decayed number of rounds
    t: float = 0.0               # day of the last update
    n: int = 0                   # raw number of rounds
    ss: float = 0.0              # decayed sum of squared residuals vs the rating at the time
    tour: str = "pga"            # tour of the player's first round (selects his prior)
    tour_seen_pga: bool = False  # has played a PGA Tour round (defines the anchor population)


def valid_rounds(rounds: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """Complete stroke-play rounds with a date (day index) for each."""
    if "tour" not in events:
        events = events.assign(tour="pga")
    ev = events[events.scoring.fillna("Medal") == "Medal"][["event_id", "start", "season",
                                                             "n_rounds", "tour"]]
    r = rounds.merge(ev, on="event_id")
    ok = (r.is_playoff != True) & r.lb_strokes.between(55, 95) & (r["round"] <= 5)  # noqa: E712
    if "holes_played" in r:            # tours without hole data (LIV) have no such column
        ok &= r.holes_played.isna() | (r.holes_played == 18)
    r = r[ok].copy()
    r["day"] = (r.start - pd.Timestamp("2000-01-01", tz="UTC")).dt.days + r["round"] - 1
    return r[["event_id", "season", "start", "player_id", "round", "lb_strokes", "day", "tour"]]


def all_tour_rounds(leagues=("pga", "eur", "ntw", "liv")) -> pd.DataFrame:
    """valid_rounds of every tour whose processed tables exist (event ids prefixed by tour)."""
    from pgasim.http import REPO
    P = REPO / "data" / "processed"
    parts = []
    for lg in leagues:
        sfx = "" if lg == "pga" else f"_{lg}"
        if not (P / f"rounds{sfx}.parquet").exists():
            continue
        ev = pd.read_parquet(P / f"events{sfx}.parquet").assign(tour=lg)
        r = valid_rounds(pd.read_parquet(P / f"rounds{sfx}.parquet"), ev)
        if lg != "pga":
            r["event_id"] = lg + ":" + r.event_id.astype(str)
        parts.append(r)
    return pd.concat(parts, ignore_index=True)


@dataclass
class Ratings:
    params: SkillParams = field(default_factory=SkillParams)
    hist: dict = field(default_factory=dict)
    _am_week: int = -1
    _am_value: float = 0.0

    def prior(self, pid: str, tour: str | None = None) -> float:
        p = self.params
        h = self.hist.get(pid)
        t = h.tour if h is not None else tour
        if p.prior_by_tour and t in p.prior_by_tour:
            return p.prior_by_tour[t]
        return p.prior_new

    def rating(self, pid: str, day: float, tour: str | None = None,
               prior: float | None = None) -> tuple[float, float, int]:
        """(mean, effective rounds, raw rounds) as of `day`, before anything on `day`.
        `prior` overrides the player's prior (e.g. from his world ranking)."""
        p = self.params
        h = self.hist.get(pid)
        pr = self.prior(pid, tour) if prior is None else prior
        if h is None:
            return pr, 0.0, 0
        d = np.exp(-(day - h.t) / p.tau_days)
        s, w = h.s * d, h.w * d
        return (p.k0 * pr + s) / (p.k0 + w), w, h.n

    def active_mean(self, day: float, window: float = 365.0) -> float:
        """Mean rating of players with a round in the past `window` days (0 if none).
        Computed once per calendar week (several tours play the same week)."""
        wk = int(day // 7)
        if self._am_week == wk:
            return self._am_value
        vals = [self.rating(p, day)[0] for p, h in self.hist.items()
                if day - h.t <= window and h.n >= 10 and h.tour_seen_pga]
        self._am_week, self._am_value = wk, (float(np.mean(vals)) if vals else 0.0)
        return self._am_value

    def update(self, pid: str, day: float, sg: float, pre: float, tour: str = "pga") -> None:
        p = self.params
        h = self.hist.setdefault(pid, _Hist(t=day, tour=tour))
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
        h.tour_seen_pga = h.tour_seen_pga or tour == "pga"


def run_ratings(r: pd.DataFrame, params: SkillParams | None = None,
                owgr: pd.DataFrame | None = None, return_state: bool = False):
    """Process all events in date order. Returns one row per (event, player, round) with the
    pre-event rating and the round's strokes gained. `owgr` (event_id, player_id, log_points,
    from pgasim.models.owgr.owgr_asof) sets players' priors when params.owgr_a is set."""
    R = Ratings(params or SkillParams())
    use_owgr = owgr is not None and R.params.owgr_a is not None
    lp = (owgr.set_index(["event_id", "player_id"]).log_points.to_dict() if use_owgr else {})
    out = []
    for eid, g in r.sort_values(["start", "event_id"]).groupby(["start", "event_id"], sort=False):
        day0 = g.day.min()
        tour = g.tour.iloc[0] if "tour" in g else "pga"
        pids = g.player_id.unique()
        pp = R.params
        pre = {p: R.rating(p, day0, tour,
                           (pp.owgr_a + pp.owgr_b * lp[(eid[1], p)]) if (eid[1], p) in lp else None)
               for p in pids}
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
            R.update(pid, day, sg, p, tour)
        out.append(g)
    df = pd.concat(out, ignore_index=True)
    return (df, R) if return_state else df


def current_ratings(player_ids, when: pd.Timestamp) -> pd.DataFrame:
    """Ratings as of `when` for a live field: all tours' history, OWGR prior from the latest
    ranking week before `when`. Returns player_id -> pre, pre_w."""
    from pgasim.models.owgr import EPS, P as OP
    r = all_tour_rounds()
    r = r[r.start < when]
    from pgasim.models.owgr import owgr_asof
    _, R = run_ratings(r, SkillParams(), owgr_asof(r), return_state=True)
    day = (when - pd.Timestamp("2000-01-01", tz="UTC")).days
    pr = {}
    try:
        op = pd.read_parquet(OP / "owgr_players.parquet").dropna(subset=["owgr_id"])
        wk = pd.read_parquet(OP / "owgr_weekly.parquet")
        wk = wk[wk.week_end < when].sort_values("week_end").groupby("owgr_id").last()
        pts = op.assign(owgr_id=op.owgr_id.astype("int64")).join(wk.points_avg, on="owgr_id")
        pr = dict(zip(pts.player_id.astype(str), pts.points_avg))
    except FileNotFoundError:
        pass
    p = R.params
    rows = []
    for pid in player_ids:
        prior = (p.owgr_a + p.owgr_b * np.log(pr[pid] + EPS)) if pid in pr and pd.notna(pr[pid]) else None
        m, w, n = R.rating(pid, day, "pga", prior)
        rows.append(dict(player_id=pid, pre=m, pre_w=w, pre_n=n))
    return pd.DataFrame(rows).set_index("player_id")


def pre_event_ratings(rated: pd.DataFrame) -> pd.DataFrame:
    """One row per (event, player): the rating used for that event."""
    return rated.drop_duplicates(["event_id", "player_id"])[
        ["event_id", "season", "start", "player_id", "pre", "pre_w", "pre_n"]]

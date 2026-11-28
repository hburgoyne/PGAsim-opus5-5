"""Phase-0 market audit helpers: event matching, phases, de-vig, snapshot extraction."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from pgasim.http import REPO

P = REPO / "data" / "processed"

_STOP = {"the", "championship", "open", "classic", "invitational", "tournament", "presented",
         "by", "of", "in", "at", "winner", "champion", "pga", "tour", "2025", "2026", "2027", "and"}


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(s).lower()) if w not in _STOP}


def match_events(kev: pd.DataFrame, kmk: pd.DataFrame, espn_events: pd.DataFrame) -> pd.DataFrame:
    """Map Kalshi events to ESPN event ids using settlement date and name overlap."""
    settle = kmk.groupby("event_ticker").settlement_ts.max()
    rows = []
    for _, e in kev.iterrows():
        t = settle.get(e.event_ticker)
        if t is None or pd.isna(t):
            continue
        cand = espn_events[(espn_events.end >= t - pd.Timedelta(days=4)) &
                           (espn_events.end <= t + pd.Timedelta(days=2))]
        if cand.empty:
            continue
        name = f"{e.sub_title} {e.title} {e.competition}"
        tok = _tokens(name)
        score = cand.name.map(lambda n: len(tok & _tokens(n)))
        best = cand.loc[score.idxmax()]
        if score.max() == 0 and len(cand) > 1:
            continue
        rows.append(dict(event_ticker=e.event_ticker, espn_id=best.event_id, espn_name=best["name"],
                         name_overlap=int(score.max())))
    return pd.DataFrame(rows)


def round_windows(rounds: pd.DataFrame, event_id: str) -> pd.DataFrame:
    """Start of each round = first tee time of that round (playoff rows excluded)."""
    r = rounds[(rounds.event_id == event_id) & (rounds.is_playoff != True)]  # noqa: E712
    w = r.groupby("round").tee_time.min().dropna().sort_index()
    return w.rename("start").reset_index()


def phase_of(times: pd.Series, starts: pd.DataFrame) -> pd.Series:
    """'pre' before the first tee time of R1, then 'R1'..'R4' until the next round starts."""
    out = pd.Series("pre", index=times.index, dtype=object)
    for _, s in starts.iterrows():
        out[times >= s.start] = f"R{int(s['round'])}"
    return out


def power_devig(p: np.ndarray, target: float = 1.0) -> np.ndarray:
    """Find k with sum(p**k) = target (bisection on k); handles the longshot overround."""
    p = np.clip(np.asarray(p, float), 1e-6, 1.0)
    lo, hi = 0.2, 5.0
    for _ in range(60):
        k = 0.5 * (lo + hi)
        s = (p ** k).sum()
        if s > target:
            lo = k
        else:
            hi = k
    q = p ** (0.5 * (lo + hi))
    return q / q.sum() * target


def linear_devig(p: np.ndarray, target: float = 1.0) -> np.ndarray:
    p = np.asarray(p, float)
    return p / p.sum() * target


def quote_grid(c: pd.DataFrame, event_ticker: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hourly bid and ask for every market of an event, carried forward (Kalshi omits candles for
    hours in which nothing changed). Quotes that are not usable are set to NaN:
    no ask (>= $1), or no bid while the ask is above 5c (placeholder listings such as 0/49c).
    """
    x = c[c.event_ticker == event_ticker]
    if x.empty:
        return pd.DataFrame(), pd.DataFrame()
    bid = x.pivot_table(index="time", columns="ticker", values="bid_close", aggfunc="last")
    ask = x.pivot_table(index="time", columns="ticker", values="ask_close", aggfunc="last")
    idx = pd.date_range(bid.index.min(), bid.index.max(), freq="h")
    bid = bid.reindex(idx).ffill()
    ask = ask.reindex(idx).ffill()
    bad = (ask >= 1) | ((bid <= 0) & (ask > 0.05)) | bid.isna() | ask.isna()
    return bid.mask(bad), ask.mask(bad)

"""Phase-0 market audit helpers: event matching, phases, de-vig, snapshot extraction."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from pgasim.http import REPO

P = REPO / "data" / "processed"

_STOP = {"the", "championship", "open", "classic", "invitational", "tournament", "presented",
         "by", "of", "in", "at", "winner", "champion", "pga", "tour", "2025", "2026", "2027", "and"}
# generic words only: used when the distinctive tokens leave nothing ("The Open Championship",
# "PGA Championship")
_STOP_MIN = {"the", "by", "of", "in", "at", "and", "presented", "winner", "champion", "tour",
             "2025", "2026", "2027", "on"}


def book_code(event_ticker: str) -> str:
    """Tournament code shared by an event's Kalshi books ("KXPGAR1LEAD-THOC26" -> "THOC26").
    The 2025 majors' winner books carry only the year ("KXMASTERS-25", "KXPGA-25"): there the full
    ticker is returned, so the four majors are never mixed under one code."""
    parts = str(event_ticker).split("-")
    if len(parts) < 2:
        return str(event_ticker)
    return parts[1] if not parts[1].isdigit() else str(event_ticker)


def _tokens(s: str, stop=_STOP) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(s).lower()) if w not in stop}


def match_events(kev: pd.DataFrame, kmk: pd.DataFrame, espn_events: pd.DataFrame) -> pd.DataFrame:
    """Map Kalshi events to ESPN event ids using settlement date and name overlap.

    The score is the overlap of distinctive name tokens, ties broken by the overlap of all
    non-generic tokens; at least one token must be shared (no date-only matches). Each ESPN event
    keeps only its most traded Kalshi event of the given kind (one winner book per tournament)."""
    settle = kmk.groupby("event_ticker").settlement_ts.max()
    vol = kmk.groupby("event_ticker").volume.sum()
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
        tok, tok_all = _tokens(name), _tokens(name, _STOP_MIN)
        s1 = cand.name.map(lambda n: len(tok & _tokens(n)))
        s2 = cand.name.map(lambda n: len(tok_all & _tokens(n, _STOP_MIN)))
        # last tie-break: share of the ESPN name's tokens matched ("The Open" vs "Barracuda
        # Championship" for "The Open Championship")
        s3 = cand.name.map(lambda n: len(tok_all & _tokens(n, _STOP_MIN)) / max(1, len(_tokens(n, _STOP_MIN))))
        score = s1 * 100 + s2 + s3
        if s2.max() == 0:
            continue
        best = cand.loc[score.idxmax()]
        if (score == score.max()).sum() > 1:       # ambiguous between same-week events
            continue
        rows.append(dict(event_ticker=e.event_ticker, espn_id=best.event_id, espn_name=best["name"],
                         name_overlap=int(s1.max()), volume=float(vol.get(e.event_ticker, 0) or 0)))
    out = pd.DataFrame(rows, columns=["event_ticker", "espn_id", "espn_name", "name_overlap", "volume"])
    out = (out.sort_values("volume", ascending=False, kind="stable").drop_duplicates("espn_id")
              .sort_index().drop(columns="volume"))
    return out.reset_index(drop=True)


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
    hours in which nothing changed). Quotes that are not usable are set to NaN: no bid and no
    ask, or no bid while the ask is above 5c (placeholder listings such as 0/49c). A bid with no
    ask (ask $1) is kept: it is the market saying the player has (nearly) won, and masking it
    carried an older, much lower mid forward exactly then (review 2026-11-28).
    """
    x = c[c.event_ticker == event_ticker]
    if x.empty:
        return pd.DataFrame(), pd.DataFrame()
    bid = x.pivot_table(index="time", columns="ticker", values="bid_close", aggfunc="last")
    ask = x.pivot_table(index="time", columns="ticker", values="ask_close", aggfunc="last")
    idx = pd.date_range(bid.index.min(), bid.index.max(), freq="h")
    bid = bid.reindex(idx).ffill()
    ask = ask.reindex(idx).ffill()
    bad = ((ask >= 1) & (bid <= 0)) | ((bid <= 0) & (ask > 0.05)) | bid.isna() | ask.isna()
    return bid.mask(bad), ask.mask(bad)

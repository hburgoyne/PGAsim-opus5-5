"""Kalshi public market-data fetcher (no auth needed), with a raw disk cache.

Kalshi moves settled markets to /historical/* once they are older than the cutoff returned by
/historical/cutoff; newer markets are served by the normal endpoints. Both are tried here.
Prices are strings in dollars ("0.0100"); volumes and open interest are strings because contracts
can be fractional.
"""
from __future__ import annotations

from typing import Iterator

from pgasim.http import Client, cache_path, cached

BASE = "https://api.elections.kalshi.com/trade-api/v2"

# Series that cover PGA Tour events (verified by listing every Golf-tagged series on 2026-11-28).
# Everything else tagged Golf is LIV, DP World Tour, LPGA, Champions, team events or futures.
PGA_SERIES = {
    # winner
    "KXPGATOUR": "winner",
    "KXMASTERS": "winner", "KXPGA": "winner", "KXUSOPEN": "winner", "KXTHEOPEN": "winner",
    "KXPHOENIXOPEN": "winner", "KXGOLF": "winner",
    # not single-tournament PGA winner books: KXGOLFTOURN (Asian Games, celebrity events),
    # KXPGAWIN ("any LIV golfer to win")
    "KXGOLFTOURN": "other_winner", "KXPGAWIN": "special",
    # finishing position
    "KXPGATOP5": "top5", "KXPGATOP10": "top10", "KXPGATOP20": "top20", "KXPGATOP40": "top40",
    "KXPGAMAKECUT": "make_cut", "KXMASTERSCUT": "make_cut",
    # matchups
    "KXPGAH2H": "h2h", "KXGOLFH2H": "h2h", "KXPGA3BALL": "3ball", "KXPGA5BALL": "5ball",
    "KXPGAHOLE": "hole_matchup",
    # rounds
    "KXPGAR1LEAD": "r1_lead", "KXPGAR2LEAD": "r2_lead", "KXPGAR3LEAD": "r3_lead",
    "KXPGAR1TOP5": "r1_top5", "KXPGAR1TOP10": "r1_top10", "KXPGAR1TOP20": "r1_top20",
    "KXPGAR2TOP5": "r2_top5", "KXPGAR2TOP10": "r2_top10",
    "KXPGAR3TOP5": "r3_top5", "KXPGAR3TOP10": "r3_top10",
    "KXPGAROUNDSCORE": "round_score", "KXPGAGOLFERSCORE": "round_score",
    "KXPGALOWSCORE": "low_round", "KXPGAROUNDLOW": "low_round",
    "KXPGAHOLESCORE": "hole_score",
    # event-level numbers
    "KXPGACUTLINE": "cut_line", "KXPGAWINNINGSCORE": "winning_score",
    "KXPGAWINMARGIN": "win_margin", "KXPGASTROKEMARGIN": "win_margin", "KXPGAPLAYOFF": "playoff",
    # props
    "KXPGAEAGLE": "prop", "KXPGABOGEYFREE": "prop", "KXPGAUNDERPAR": "prop",
    "KXPGABIRDIES": "prop", "KXPGAROUNDBIRDIES": "prop", "KXPGAHOLEINONE": "prop",
    "KXHOLEINONE": "prop", "KXPGAALBATROSS": "prop", "KXPGA1STTIMEWIN": "prop",
    "KXPGAWINNERREGION": "prop", "KXPGAREGION": "prop", "KXPGAWINNERWITHOUT": "prop",
    "KXPGACAT": "prop", "KXPGAPLAYERCAT": "prop",
}


class Kalshi:
    def __init__(self, per_second: float = 4.0):
        self.c = Client(BASE, per_second=per_second)

    # ---- listing ---------------------------------------------------------------------------
    def _pages(self, path: str, key: str, params: dict) -> Iterator[dict]:
        cursor = None
        while True:
            p = dict(params, limit=params.get("limit", 200))
            if cursor:
                p["cursor"] = cursor
            d = self.c.get(path, p) or {}
            yield from d.get(key, [])
            cursor = d.get("cursor")
            if not cursor:
                return

    def series(self, ticker: str, refresh: bool = False) -> dict | None:
        return cached(cache_path("kalshi", "series", ticker),
                      lambda: (self.c.get(f"series/{ticker}") or {}).get("series"), refresh)

    def events(self, series_ticker: str, refresh: bool = False) -> list[dict]:
        """All events of a series (open and settled), without nested markets."""
        return cached(cache_path("kalshi", "events", series_ticker),
                      lambda: list(self._pages("events", "events",
                                               {"series_ticker": series_ticker})), refresh)

    def markets(self, event_ticker: str, refresh: bool = False) -> list[dict]:
        """Every market of an event, merging the live and historical endpoints."""
        def fetch():
            out = {}
            for path in ("historical/markets", "markets"):
                for m in self._pages(path, "markets", {"event_ticker": event_ticker, "limit": 1000}):
                    out.setdefault(m["ticker"], m)
            return sorted(out.values(), key=lambda m: m["ticker"])
        series = event_ticker.split("-")[0]
        return cached(cache_path("kalshi", "markets", series, event_ticker), fetch, refresh)

    # ---- prices ----------------------------------------------------------------------------
    def candles(self, series_ticker: str, ticker: str, start_ts: int, end_ts: int,
                period: int = 60, historical: bool = True, refresh: bool = False) -> list[dict]:
        """OHLC candles (trade price, yes bid, yes ask, volume, OI). period in minutes: 1, 60, 1440.

        Kalshi caps candles per request, so long spans are split into chunks.
        """
        max_n = 4000
        step = period * 60 * max_n

        def fetch():
            out = []
            t = start_ts
            while t < end_ts:
                hi = min(end_ts, t + step)
                params = {"start_ts": t, "end_ts": hi, "period_interval": period}
                d = None
                if historical:
                    d = self.c.get(f"historical/markets/{ticker}/candlesticks", params)
                if not d or not d.get("candlesticks"):
                    d = self.c.get(f"series/{series_ticker}/markets/{ticker}/candlesticks", params)
                out.extend((d or {}).get("candlesticks", []))
                t = hi
            return out
        return cached(cache_path("kalshi", f"candles_{period}m", series_ticker,
                                 ticker.split("-")[1] if "-" in ticker else "x", ticker),
                      fetch, refresh)

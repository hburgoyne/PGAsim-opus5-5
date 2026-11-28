"""ESPN golf JSON (unofficial, public) fetcher with raw disk cache.

Three endpoints are used:
* scoreboard?dates=<YYYY>        -> season calendar (event ids, start/end dates)
* scoreboard?dates=<YYYYMMDD>    -> every event in play that day, with hole-by-hole scores for every
                                    player. Holes are listed in the order played, so the first hole
                                    listed is the player's starting tee (1 or 10).
* leaderboard?event=<id>         -> status (CUT/WD/DQ), position, earnings, round tee times, courses
                                    with per-hole par and yardage, playoff type, scoring system.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from pgasim.http import Client, cache_path, cached

SITE = "https://site.api.espn.com/apis/site/v2/sports/golf/{league}"
WEB = "https://site.web.api.espn.com/apis/site/v2/sports/golf"
# ESPN league slugs: pga (PGA Tour), eur (DP World Tour), ntw (Korn Ferry Tour), liv (LIV Golf)
LEAGUES = ("pga", "eur", "ntw", "liv")


class ESPN:
    def __init__(self, league: str = "pga", per_second: float = 4.0):
        self.league = league
        self.c = Client(SITE.format(league=league), per_second=per_second)
        # the PGA Tour cache lives at data/raw/espn/<kind>/; other tours under espn_<league>/
        self.root = "espn" if league == "pga" else f"espn_{league}"

    def calendar(self, season: int, refresh: bool = False) -> list[dict]:
        def fetch():
            d = self.c.get("scoreboard", {"dates": str(season)}) or {}
            return d["leagues"][0].get("calendar", [])
        return cached(cache_path(self.root, "calendar", str(season)), fetch, refresh)

    def leaderboard(self, event_id: str, refresh: bool = False) -> dict | None:
        return cached(cache_path(self.root, "leaderboard", str(event_id)),
                      lambda: self.c.get(f"{WEB}/leaderboard", {"league": self.league,
                                                                "event": event_id}),
                      refresh)

    def holes(self, event_id: str, end_date: str, refresh: bool = False) -> dict | None:
        """The scoreboard entry (with hole-by-hole linescores) of one event.

        Queried on the event's end date and, if the event is not listed that day (Monday finishes,
        date shifts), on the neighbouring days.
        """
        def fetch():
            end = datetime.fromisoformat(end_date.replace("Z", "+00:00")).date()
            for off in (0, -1, 1, -2, 2):
                day = (end + timedelta(days=off)).strftime("%Y%m%d")
                d = self.c.get("scoreboard", {"dates": day}) or {}
                for e in d.get("events", []):
                    if str(e.get("id")) == str(event_id):
                        return e
            return None
        return cached(cache_path(self.root, "holes", str(event_id)), fetch, refresh)

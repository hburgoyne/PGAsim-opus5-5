"""Fetch ESPN calendars, leaderboards and hole-by-hole scores.

usage: python -m scripts.fetch_espn 2010 2026 [league]   (pga, eur, ntw, liv)
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

from pgasim.data.espn import ESPN


def main(first: int, last: int, league: str = "pga") -> None:
    es = ESPN(league)
    now = datetime.now(timezone.utc)
    for season in range(first, last + 1):
        cal = es.calendar(season, refresh=season >= now.year)
        done = 0
        for ev in cal:
            end = datetime.fromisoformat(ev["endDate"].replace("Z", "+00:00"))
            if end > now:
                continue
            try:
                es.leaderboard(ev["id"])
                h = es.holes(ev["id"], ev["endDate"])
            except Exception as exc:  # keep going; a rerun picks up whatever failed
                print(f"  {ev['id']} {ev.get('label')}: {exc}", flush=True)
                continue
            done += h is not None
        print(f"{es.league} {season}: {len(cal)} events, {done} with hole data", flush=True)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else "pga")

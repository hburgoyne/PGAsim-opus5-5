"""Course coordinates (Open-Meteo geocoding of ESPN's course city/state) and hourly weather
(Open-Meteo historical archive), both cached under data/raw/openmeteo/.

Coordinates are those of the course's town, which is close enough for wind and rain (a few km).
"""
from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd

from pgasim.http import RAW, Client, cache_path, cached, read_cache

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}
# towns the geocoder misses (lat, lon, timezone)
OVERRIDES = {
    "St. Andrews": (56.3398, -2.7967, "Europe/London"),
    "Kent": (51.2737, 1.3661, "Europe/London"),          # Royal St George's, Sandwich
    "Jeju Island": (33.4996, 126.5312, "Asia/Seoul"),
    "Rio Grande": (18.3805, -65.8310, "America/Puerto_Rico"),
    "Erin": (43.2367, -88.3537, "America/Chicago"),       # Erin Hills
    "Southampton Parish": (32.2546, -64.8255, "Atlantic/Bermuda"),
}
HOURLY = ["temperature_2m", "precipitation", "wind_speed_10m", "wind_gusts_10m",
          "wind_direction_10m"]


class OpenMeteo:
    def __init__(self):
        self.geo = Client("https://geocoding-api.open-meteo.com/v1", per_second=2)
        self.arc = Client("https://archive-api.open-meteo.com/v1", per_second=2)

    def geocode(self, course_id: str, city: str, state: str | None, country: str | None):
        def fetch():
            d = self.geo.get("search", {"name": city, "count": 20}) or {}
            res = d.get("results") or []
            us = (state in US_STATES) or (country or "").upper() in ("USA", "US")
            best = None
            for r in res:
                if us and r.get("country_code") != "US":
                    continue
                if us and state in US_STATES and r.get("admin1") != US_STATES[state]:
                    continue
                if not us and country and country.lower() not in (
                        str(r.get("country", "")).lower(), str(r.get("country_code", "")).lower()):
                    # ESPN uses names like "Canada", "Mexico", "Scotland", "England"
                    if country.lower() not in ("scotland", "england", "wales", "northern ireland")\
                            or r.get("country_code") != "GB":
                        continue
                best = r
                break
            if best is None and city in OVERRIDES:
                lat, lon, tz = OVERRIDES[city]
                best = {"latitude": lat, "longitude": lon, "timezone": tz, "source": "manual"}
            return {"query": [city, state, country], "result": best}
        return cached(cache_path("openmeteo", "geocode", str(course_id)), fetch)

    def hourly(self, key: str, lat: float, lon: float, start: str, end: str):
        """Hourly weather in UTC between two dates (YYYY-MM-DD, inclusive)."""
        return cached(cache_path("openmeteo", "archive", key),
                      lambda: self.arc.get("archive", {
                          "latitude": round(lat, 4), "longitude": round(lon, 4),
                          "start_date": start, "end_date": end, "hourly": ",".join(HOURLY),
                          "timezone": "UTC", "wind_speed_unit": "mph"}))


def courses_from_espn() -> pd.DataFrame:
    rows = []
    for f in glob.glob(str(RAW / "espn" / "leaderboard" / "*.json.gz")):
        d = read_cache(Path(f))
        try:
            e = d["events"][0]
        except (TypeError, KeyError, IndexError):
            continue
        for c in e.get("courses") or []:
            a = c.get("address") or {}
            rows.append(dict(event_id=Path(f).name.split(".")[0], course_id=str(c.get("id")),
                             course=c.get("name"), host=c.get("host"), city=a.get("city"),
                             state=a.get("state"), country=a.get("country")))
    return pd.DataFrame(rows)

"""Geocode every ESPN course and fetch hourly weather for every event (2016+, when tee times exist).

usage: python -m scripts.fetch_weather
Writes data/processed/courses.parquet and data/processed/weather_hourly.parquet.
"""
from __future__ import annotations

import pandas as pd

from pgasim.data.weather import HOURLY, OpenMeteo, courses_from_espn
from pgasim.http import REPO

P = REPO / "data" / "processed"


def main() -> None:
    om = OpenMeteo()
    ec = courses_from_espn()
    geo = []
    for cid, g in ec.groupby("course_id"):
        r = g.iloc[0]
        if not r.city:
            continue
        na = lambda v: None if pd.isna(v) else v  # noqa: E731
        res = om.geocode(cid, r.city, na(r.state), na(r.country))["result"]
        if res:
            geo.append(dict(course_id=cid, lat=res["latitude"], lon=res["longitude"],
                            timezone=res.get("timezone"), elevation=res.get("elevation")))
    geo = pd.DataFrame(geo)
    courses = ec.drop_duplicates("course_id").drop(columns=["event_id"]).merge(
        geo, on="course_id", how="left")
    courses.to_parquet(P / "courses.parquet", index=False)
    print(f"courses: {len(courses)}, geocoded {courses.lat.notna().sum()}")

    ev = pd.read_parquet(P / "events.parquet")
    ev = ev[ev.season >= 2016]
    # weather at the host course (first listed) of each event
    host = ec.drop_duplicates("event_id").merge(geo, on="course_id")
    ev = ev.merge(host[["event_id", "course_id", "lat", "lon"]], on="event_id")
    rows = []
    for _, e in ev.iterrows():
        a = (e.start - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        b = (e.end + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
        d = om.hourly(f"{e.event_id}_{e.course_id}", e.lat, e.lon, a, b)
        if not d or "hourly" not in d:
            continue
        h = pd.DataFrame(d["hourly"])
        h["event_id"], h["course_id"] = e.event_id, e.course_id
        rows.append(h)
    w = pd.concat(rows)
    w["time"] = pd.to_datetime(w.time, utc=True)
    w = w[["event_id", "course_id", "time"] + HOURLY]
    w.to_parquet(P / "weather_hourly.parquet", index=False)
    print(f"weather_hourly: {len(w):,} rows, {w.event_id.nunique()} events")


if __name__ == "__main__":
    main()

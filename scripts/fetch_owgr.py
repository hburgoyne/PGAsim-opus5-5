"""Official World Golf Ranking history for every player in a PGA Tour field since 2014.

Players are matched by name: first against the current ranking list (all ~9,500 ranked players),
then with OWGR's player search for the rest. For each matched player the weekly ranking history
(rank and points average) is cached under data/raw/owgr/history/<owgr id>.json.gz.

usage: python -m scripts.fetch_owgr
Writes data/processed/owgr_players.parquet (ESPN player -> OWGR id) and owgr_weekly.parquet.
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

from pgasim.http import REPO, Client, cache_path, cached

API = "https://apiweb.owgr.com/api/owgr"
P = REPO / "data" / "processed"


def key(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", s.lower())


def main() -> None:
    c = Client(API, per_second=2)
    current = []
    for page in range(1, 8):
        d = cached(cache_path("owgr", "current", f"page{page}"),
                   lambda page=page: c.get("rankings/getRankings", {
                       "regionId": 0, "pageSize": 2000, "pageNumber": page, "countryId": 0,
                       "sortString": "Rank ASC"}))
        rows = (d or {}).get("rankingsList", [])
        current += [r["player"] for r in rows]
        if len(rows) < 2000:
            break
    by_key = {}
    for p in current:
        by_key.setdefault(key(p["fullName"]), p["id"])

    ev = pd.read_parquet(P / "events.parquet")[["event_id", "season"]]
    res = pd.read_parquet(P / "results.parquet").merge(ev)
    names = res[res.season >= 2014].drop_duplicates("player_id")[["player_id", "name"]]
    out = []
    for _, r in names.iterrows():
        k = key(r["name"])
        oid = by_key.get(k)
        src = "current"
        if oid is None:
            d = cached(cache_path("owgr", "search", k),
                       lambda n=r["name"]: c.get("search/getSearchPlayers", {"searchTerm": n}))
            hits = [x["player"] for x in (d or {}).get("rankingsList", [])
                    if key(x["player"]["fullName"]) == k]
            oid = hits[0]["id"] if len(hits) == 1 else None
            src = "search" if oid else ("ambiguous" if hits else "none")
        out.append(dict(player_id=r.player_id, name=r["name"], owgr_id=oid, match=src))
    m = pd.DataFrame(out)
    m.to_parquet(P / "owgr_players.parquet", index=False)
    print(m.match.value_counts().to_dict(), flush=True)

    weekly = []
    for oid in m.owgr_id.dropna().astype(int).unique():
        h = cached(cache_path("owgr", "history", str(oid)),
                   lambda oid=oid: c.get("playerprofile/getPlayerRankingHistory", {"playerId": oid}))
        for w in h or []:
            weekly.append((oid, w["weekEndDate"], w["rankTo"], w["pointsAverage"]))
    wk = pd.DataFrame(weekly, columns=["owgr_id", "week_end", "rank", "points_avg"])
    wk["week_end"] = pd.to_datetime(wk.week_end, utc=True, format="mixed")
    wk.to_parquet(P / "owgr_weekly.parquet", index=False)
    print(f"owgr_weekly: {len(wk):,} rows, {wk.owgr_id.nunique()} players")


if __name__ == "__main__":
    main()

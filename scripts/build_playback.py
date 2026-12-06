"""Replay past events through the live engine and write UI playback files.

usage: python -m scripts.build_playback [season] [max_events] [--rebuild]
Events already in the index are skipped unless --rebuild (needed after any engine change).
Writes data/playback/index.json (one row per event, with the paper results) and
data/playback/<event_id>.json (frames: leaderboard top 30, probabilities, alerts, books).
Each event starts from its own $1,000 (per-event view for the desk); chaining these per-event
returns is NOT a season result. The season on one account is scripts/build_season.py
(data/playback/season.json), which the desk's season card shows.
"""
from __future__ import annotations

import json
import sys
import time

import pandas as pd

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.live.engine import Engine
from pgasim.live.feed import HistoricalFeed

P = REPO / "data" / "processed"
OUT = tagged(REPO / "data" / "playback")      # T1 sensitivity runs write data/playback_<tag>
KEEP = 30
COLS = ["id", "name", "alive", "to_par", "holes", "thru", "today", "win", "win_mkt", "win_blend",
        "top10", "make_cut", "rl_model", "rl_market", "rl_blend"]


def compact(st: dict) -> dict:
    pl = [p for p in st["players"] if p["alive"]][:KEEP]
    held = set()
    for b in st["books"].values():
        held |= set(b["yes"]) | set(b["no"])
    return dict(t=st["time"], r=st["target_round"], f=st["final"],
                p=[[p.get(c) for c in COLS] for p in pl], bank=st["bankroll"], wbank=st["winner_bankroll"],
                books=st["books"], settled=st["settled"])


def main(season: int, limit: int | None, rebuild: bool = False) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ev = pd.read_parquet(P / "events.parquet")
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    codes = set(kmk[kmk.kind.isin(["r1_lead", "r2_lead", "r3_lead"])].event_ticker.str.split("-").str[1])
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    idx_path = OUT / "index.json"
    index = {e["id"]: e for e in json.loads(idx_path.read_text())} if idx_path.exists() else {}
    todo = ev[(ev.season == season) & (ev.scoring == "Medal")].sort_values("start")
    n = 0
    for _, e in todo.iterrows():
        if limit and n >= limit:
            break
        if e.event_id in index and not rebuild:
            continue
        try:
            feed = HistoricalFeed(e.event_id)
        except Exception as exc:
            print(e.event_id, e["name"], "skipped:", exc, flush=True)
            continue
        if feed.code not in codes:
            continue
        t0 = time.time()
        eng = Engine(feed, rat[rat.event_id == e.event_id].set_index("player_id"), n_sims=1000)
        frames, alerts = [], []
        for t in feed.times():
            st = eng.step(feed.frame(t))
            frames.append(compact(st))
        alerts = eng.s.alerts
        tick = feed.markets.set_index("ticker").player_id.astype(str).to_dict()
        names = dict(zip(feed.res.player_id.astype(str), feed.res.name))
        data = dict(id=e.event_id, name=e["name"], season=season, code=feed.code, cols=COLS,
                    tickers=tick, names=names, frames=frames, alerts=alerts, history=eng.s.history)
        (OUT / f"{e.event_id}.json").write_text(json.dumps(data, separators=(",", ":")))
        index[e.event_id] = dict(id=e.event_id, name=e["name"], start=str(e.start.date()), code=feed.code,
                                 frames=len(frames), settled=eng.s.settled, bank_after=eng.s.bankroll)
        idx_path.write_text(json.dumps(sorted(index.values(), key=lambda x: x["start"]), indent=0))
        print(e.event_id, e["name"], f"{len(frames)} frames {time.time()-t0:.0f}s",
              {k: v["R"] for k, v in eng.s.settled.items()}, flush=True)
        n += 1


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--rebuild"]
    main(int(args[0]) if args else 2026, int(args[1]) if len(args) > 1 else None, "--rebuild" in sys.argv)

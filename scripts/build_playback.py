"""Replay past events through the live engine and write UI playback files.

usage: python -m scripts.build_playback [season] [max_events]
       python -m scripts.build_playback summary     (G per book from data/playback/index.json)
Writes data/playback/index.json (one row per event, with the paper results) and
data/playback/<event_id>.json (frames: leaderboard top 30, probabilities, alerts, books).
"""
from __future__ import annotations

import json
import sys
import time

import pandas as pd

from pgasim.http import REPO
from pgasim.live.engine import Engine
from pgasim.live.feed import HistoricalFeed
from pgasim.markets.audit import book_code

P = REPO / "data" / "processed"
OUT = REPO / "data" / "playback"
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


def main(season: int, limit: int | None) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    ev = pd.read_parquet(P / "events.parquet")
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    codes = set(kmk[kmk.kind.isin(["r1_lead", "r2_lead", "r3_lead"])].event_ticker.map(book_code))
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    idx_path = OUT / "index.json"
    index = {e["id"]: e for e in json.loads(idx_path.read_text())} if idx_path.exists() else {}
    todo = ev[(ev.season == season) & (ev.scoring == "Medal")].sort_values("start")
    n = 0
    for _, e in todo.iterrows():
        if limit and n >= limit:
            break
        if e.event_id in index:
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


def summary(split: str = "2026-07-01") -> None:
    """Replay G = mean ln(1 + R) per settled book, round leaders and the winner shadow book,
    by half (fit = events starting before `split`), with an event-round bootstrap 95 % CI."""
    import numpy as np
    rows = [dict(start=e["start"], book=k, R=v["R"])
            for e in json.loads((OUT / "index.json").read_text()) for k, v in (e["settled"] or {}).items()]
    d = pd.DataFrame(rows)
    d["G"], d["half"] = np.log1p(d.R), np.where(d.start >= split, "test", "fit")
    rng = np.random.default_rng(0)
    for (half, w), g in d.groupby(["half", d.book == "W"]):
        bs = [rng.choice(g.G.to_numpy(), len(g)).mean() for _ in range(5000)]
        print(f"{half:4s} {'winner (shadow)' if w else 'round leaders':15s} n={len(g):3d} "
              f"G={g.G.mean():+.4f} CI=[{np.percentile(bs, 2.5):+.4f}, {np.percentile(bs, 97.5):+.4f}]")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "summary":
        summary()
    else:
        main(int(sys.argv[1]) if len(sys.argv) > 1 else 2026, int(sys.argv[2]) if len(sys.argv) > 2 else None)

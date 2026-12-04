"""Live tooling for tournament weeks (run on the always-on machine).

  python -m scripts.live prep             refresh results (all tours), tables, OWGR, DataGolf snapshot
  python -m scripts.live record           record ESPN + Kalshi every 60 s (no model)
  python -m scripts.live run [--port N]   record + engine + paper trading + UI at http://localhost:8765
  python -m scripts.live replay <dir>     replay a recorded event through the engine into a
                                          playback file viewable in the UI
  python -m scripts.live size             disk used by data/live, per event and per recorded day

Paper trading only: nothing here places real orders.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from pgasim.http import REPO

LIVE = REPO / "data" / "live"
UI = REPO / "ui"


def prep() -> None:
    year = pd.Timestamp.now().year
    cmds = [[sys.executable, "-m", "scripts.fetch_espn", str(year - 1), str(year + 1), lg]
            for lg in ("pga", "eur", "ntw", "liv")]
    cmds += [[sys.executable, "-m", "pgasim.data.build", lg] for lg in ("pga", "eur", "ntw", "liv")]
    cmds += [[sys.executable, "-m", "scripts.fetch_owgr"], [sys.executable, "-m", "scripts.snapshot_datagolf"]]
    for c in cmds:
        print("$", " ".join(c[2:]), flush=True)
        subprocess.run(c, cwd=REPO, check=False)


def engine_loop(event_dir: Path, every: int, stop: threading.Event) -> None:
    from pgasim.live.engine import Engine
    from pgasim.live.feed import LiveFeed
    from pgasim.models.skill import current_ratings
    feed = LiveFeed(event_dir)
    eng = None
    while not stop.is_set():
        try:
            f = feed.frame()
            if f.event is None or f.players.empty:
                time.sleep(every)
                continue
            if eng is None:
                rat = current_ratings(f.players.player_id.tolist(), f.event.start)
                eng = Engine(feed, rat, n_sims=1500)
                # After a restart, rebuild positions, orders, settled rounds and chart history by
                # stepping through what was recorded so far (5-minute frames, ~1-2 min per event
                # day). The paper record is therefore always the current rules applied to the
                # whole recording, never a mix of runs.
                past = [t for t in feed.times() if t < f.time]
                if past:
                    print(f"catching up {len(past)} recorded frames for {event_dir.name}", flush=True)
                    for t in past:
                        pf = feed.frame(t)
                        if pf.event is None or pf.players.empty:
                            continue
                        try:
                            eng.step(pf)
                        except Exception as exc:     # same tolerance as the live loop below
                            print("engine error (catch-up):", t, exc, flush=True)
                    f = feed.frame()
            st = eng.step(f)
            # The engine's history holds the top 12 by win probability each frame (players are in
            # leaderboard order, so taking the first N missed favourites before the event). Thin it
            # to ~600 points over the whole run so state.json stays small; always keep the latest.
            hist = eng.s.history
            step = -(-len(hist) // 600)
            keep = hist[::step] + ([hist[-1]] if (len(hist) - 1) % step else [])
            st["history"] = [dict(t=h["time"], win=h["win"], pos=h.get("pos", {})) for h in keep]
            st["mode"] = "live"
            tmp = event_dir / "state.json.tmp"
            tmp.write_text(json.dumps(st, separators=(",", ":")))
            tmp.replace(event_dir / "state.json")
            shutil.copyfile(event_dir / "state.json", UI / "live_state.json")
            (event_dir / "paper_state.json").write_text(json.dumps(
                dict(bankroll=eng.s.bankroll, winner_bankroll=eng.s.winner_bankroll, settled=eng.s.settled,
                     alerts=eng.s.alerts), indent=1))
            for a in eng.s.alerts[-5:]:
                if a["status"] == "open":
                    print(a["time"], a["text"], flush=True)
        except Exception as exc:                 # keep the loop alive through bad frames
            print("engine error:", exc, flush=True)
        stop.wait(every)


def prepare_ui() -> None:
    """ui/index.html = the published page (ui/desk.html) in a standard document, and the
    playback files beside it, so the same page runs live on localhost."""
    body = (UI / "desk.html").read_text()
    (UI / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1,viewport-fit=cover"><style>[hidden]{display:none!important}'
        'body{margin:0}</style></head><body>' + body + "</body></html>")
    link = UI / "playback"
    if link.is_symlink() and not link.exists():   # dangling, e.g. after the clone was moved
        link.unlink()
    if not link.exists():
        link.symlink_to(Path("..") / "data" / "playback", target_is_directory=True)


def run(port: int) -> None:
    from pgasim.live.recorder import Recorder
    prepare_ui()
    rec = Recorder(60)
    stop = threading.Event()
    threading.Thread(target=rec.run, daemon=True).start()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(UI))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"UI: http://localhost:{port}/  (paper trading only)", flush=True)
    started = set()
    while True:
        for d in sorted(LIVE.glob("*/scoreboard")):
            ev_dir = d.parent
            if ev_dir.name not in started and (time.time() - max(f.stat().st_mtime for f in d.iterdir())) < 3600:
                started.add(ev_dir.name)
                threading.Thread(target=engine_loop, args=(ev_dir, 60, stop), daemon=True).start()
                print("engine started for", ev_dir.name, flush=True)
        time.sleep(60)


def replay(event_dir: Path) -> None:
    from pgasim.live.engine import Engine
    from pgasim.live.feed import LiveFeed
    from pgasim.models.skill import current_ratings
    from scripts.build_playback import COLS, compact
    feed = LiveFeed(event_dir)
    ts = feed.times()
    f0 = feed.frame(ts[0])
    eng = Engine(feed, current_ratings(f0.players.player_id.tolist(), f0.event.start), n_sims=1000)
    frames = [compact(eng.step(feed.frame(t))) for t in ts]
    out = REPO / "data" / "playback" / f"live_{event_dir.name}.json"
    out.write_text(json.dumps(dict(id=event_dir.name, name=f0.event.name, cols=COLS, frames=frames,
                                   alerts=eng.s.alerts, history=eng.s.history), separators=(",", ":")))
    print("wrote", out, {k: v["R"] for k, v in eng.s.settled.items()})


def size() -> None:
    """Disk used by the recordings: per event, per kind, and per UTC day recorded."""
    total = 0
    for ev in sorted(p for p in LIVE.glob("*") if p.is_dir()):
        files = [f for f in ev.rglob("*") if f.is_file()]
        b = sum(f.stat().st_size for f in files)
        total += b
        days = {f.name[:8] for f in files if f.name[:8].isdigit()}
        kinds = {k.name: sum(f.stat().st_size for f in k.glob("*")) for k in ev.iterdir() if k.is_dir()}
        per_day = b / max(1, len(days))
        print(f"{ev.name}: {b / 1e6:8.1f} MB, {len(files):6d} files, {len(days)} days "
              f"({per_day / 1e6:.1f} MB/day)  " + "  ".join(f"{k} {v / 1e6:.1f}" for k, v in sorted(kinds.items())))
    print(f"total {total / 1e9:.2f} GB in {LIVE}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "record", "run", "replay", "size"])
    ap.add_argument("dir", nargs="?")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    if a.cmd == "prep":
        prep()
    elif a.cmd == "record":
        from pgasim.live.recorder import Recorder
        Recorder(60).run()
    elif a.cmd == "run":
        run(a.port)
    elif a.cmd == "size":
        size()
    else:
        replay(Path(a.dir))

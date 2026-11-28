"""Live tooling for tournament weeks (run on the always-on machine).

  python -m scripts.live prep             refresh results (all tours), tables, OWGR, DataGolf snapshot
  python -m scripts.live record           record ESPN + Kalshi every 60 s (no model)
  python -m scripts.live run [--port N]   record + engine + paper trading + UI at http://localhost:8765
  python -m scripts.live replay <dir>     replay a recorded event through the engine into a
                                          playback file viewable in the UI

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
                e_ = Engine(feed, rat, n_sims=1500)
                state_file = event_dir / "engine_state.pkl"
                if state_file.exists():
                    # resume books, ledgers, pending orders, settled rounds and alerts exactly;
                    # an unreadable file stops the engine rather than restart from $1000
                    try:
                        e_.restore(state_file)
                    except Exception as exc:
                        print(f"cannot read {state_file} ({exc}); engine NOT started for {event_dir.name}",
                              flush=True)
                        return
                eng = e_
            st = eng.step(f)
            # the engine's own history survives a restart (restore), a local list would not
            st["history"] = [dict(t=h["time"], win=h["win"]) for h in eng.s.history[-600:]]
            st["mode"] = "live"
            # age of the newest recordings, so the desk can flag a stalled recorder (st.time is
            # just the engine's clock)
            last = [feed._files(k)[-1] for k in ("scoreboard", "kalshi") if feed._files(k)]
            st["data_time"] = str(min(feed._stamp(x) for x in last)) if last else None
            tmp = event_dir / "state.json.tmp"
            tmp.write_text(json.dumps(st, separators=(",", ":")))
            tmp.replace(event_dir / "state.json")
            ui_tmp = UI / "live_state.json.tmp"     # atomic, so the UI never reads a half-written file
            shutil.copyfile(event_dir / "state.json", ui_tmp)
            ui_tmp.replace(UI / "live_state.json")
            eng.save(event_dir / "engine_state.pkl")
            ptmp = event_dir / "paper_state.json.tmp"    # human-readable summary (not used to resume)
            ptmp.write_text(json.dumps(
                dict(bankroll=eng.s.bankroll, winner_bankroll=eng.s.winner_bankroll, settled=eng.s.settled,
                     alerts=eng.s.alerts), indent=1))
            ptmp.replace(event_dir / "paper_state.json")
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
    if not link.exists():
        link.symlink_to(REPO / "data" / "playback", target_is_directory=True)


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
    frames, tick, names = [], {}, {}
    for t in ts:
        fr = feed.frame(t)
        if len(fr.quotes):           # the UI needs ticker -> player and player -> name (as build_playback)
            tick.update(zip(fr.quotes.ticker, fr.quotes.player_id.astype(str)))
        names.update(zip(fr.players.player_id.astype(str), fr.players.name))
        frames.append(compact(eng.step(fr)))
    out = REPO / "data" / "playback" / f"live_{event_dir.name}.json"
    out.write_text(json.dumps(dict(id=event_dir.name, name=f0.event.name, cols=COLS, frames=frames,
                                   tickers=tick, names=names,
                                   alerts=eng.s.alerts, history=eng.s.history), separators=(",", ":")))
    print("wrote", out, {k: v["R"] for k, v in eng.s.settled.items()})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "record", "run", "replay"])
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
    else:
        replay(Path(a.dir))

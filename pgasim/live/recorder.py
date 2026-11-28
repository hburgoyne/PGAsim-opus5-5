"""Live recorder: ESPN leaderboard / hole-by-hole and Kalshi markets for the current PGA Tour
event, saved raw so every session can be replayed exactly.

Layout: data/live/<espn event id>/<kind>/<UTC stamp>.json.gz with kind in
  scoreboard   ESPN scoreboard entry of the event (hole-by-hole), every poll
  leaderboard  ESPN leaderboard (status, tee times, courses), every 5th poll
  kalshi       {event_ticker: [markets with top of book and sizes]} for every open PGA Tour
               winner / round-leader / top-N / make-cut event of the tournament, every poll
  orderbook    {ticker: order book} for the markets priced 2-98c (top 25 by price), every 5th poll
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

from pgasim.http import REPO, Client, write_cache
from pgasim.markets.kalshi import BASE

ESPN = "https://site.api.espn.com/apis/site/v2/sports/golf/pga"
WEB = "https://site.web.api.espn.com/apis/site/v2/sports/golf"
LIVE = REPO / "data" / "live"
SERIES = {"KXPGATOUR": "winner", "KXPGAR1LEAD": "r1_lead", "KXPGAR2LEAD": "r2_lead",
          "KXPGAR3LEAD": "r3_lead", "KXPGATOP5": "top5", "KXPGATOP10": "top10",
          "KXPGATOP20": "top20", "KXPGAMAKECUT": "make_cut"}
KEEP = ("ticker", "yes_sub_title", "yes_bid_dollars", "yes_ask_dollars", "yes_bid_size_fp",
        "yes_ask_size_fp", "last_price_dollars", "volume_fp", "open_interest_fp", "status", "result")
_STOP = {"the", "championship", "open", "classic", "invitational", "tournament", "presented",
         "by", "of", "in", "at", "winner", "champion", "pga", "tour", "and", "round", "leader",
         "lead", "top", "finisher", "make", "cut", "to", "golf"}


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", str(s).lower()) if w not in _STOP}


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class Recorder:
    def __init__(self, poll_seconds: int = 60):
        self.poll = poll_seconds
        self.espn = Client(ESPN, per_second=2)
        self.web = Client(WEB, per_second=2)
        self.kalshi = Client(BASE, per_second=3)
        self.n = 0
        self.events: dict[str, str] = {}     # kalshi event ticker -> kind
        self.cur: str | None = None           # ESPN id being recorded
        self.cur_state: str | None = None
        self.resolved = False                 # every Kalshi market of self.cur has a result

    def current_event(self) -> dict | None:
        """The event in progress, else the next scheduled one (main field first as listed)."""
        d = self.espn.get("scoreboard") or {}
        evs = d.get("events", [])
        # the event being recorded first: in progress, or finished but not yet settled by Kalshi
        # (settlement of the paper books needs the results, which can lag ESPN's "final"), even
        # while an opposite-field event is still "in"
        for e in evs:
            if str(e["id"]) == self.cur and (e["status"]["type"].get("state") == "in" or not self.resolved):
                return e
        for e in evs:
            if e["status"]["type"].get("state") == "in":
                return e
        for e in evs:
            if e["status"]["type"].get("state") == "pre":
                return e
        return None

    def find_kalshi(self, espn_name: str) -> dict[str, str]:
        tok = _tokens(espn_name)
        out = {}
        for s, kind in SERIES.items():
            d = self.kalshi.get("events", {"series_ticker": s, "status": "open", "limit": 100}) or {}
            for e in d.get("events", []):
                name = f"{e.get('title')} {e.get('sub_title')} {(e.get('product_metadata') or {}).get('competition')}"
                if len(tok & _tokens(name)) >= max(1, min(2, len(tok))):
                    out[e["event_ticker"]] = kind
        return out

    def poll_once(self) -> str | None:
        ev = self.current_event()
        if ev is None:
            return None
        eid = str(ev["id"])
        if eid != self.cur:
            self.cur, self.resolved, self.events = eid, False, {}
        state = ev["status"]["type"].get("state")
        changed, self.cur_state = state != self.cur_state, state
        root = LIVE / eid
        write_cache(root / "scoreboard" / f"{stamp()}.json.gz", ev)
        if self.n % 5 == 0 or changed:
            lb = self.web.get("leaderboard", {"league": "pga", "event": eid})
            if lb:
                write_cache(root / "leaderboard" / f"{stamp()}.json.gz", lb)
        # refresh the event list while markets are open; after the event, keep the list (open
        # events only are searched, and closed ones would drop out before they settle)
        if (self.n % 30 == 0 and state != "post") or not self.events:
            self.events = {**self.events, **self.find_kalshi(ev["name"])}
        mk = {}
        for et, kind in self.events.items():
            d = self.kalshi.get("markets", {"event_ticker": et, "limit": 1000}) or {}
            mk[et] = dict(kind=kind, markets=[{k: m.get(k) for k in KEEP} for m in d.get("markets", [])])
        if mk:
            write_cache(root / "kalshi" / f"{stamp()}.json.gz", mk)
            allm = [m for v in mk.values() if v["kind"] in ("winner", "r1_lead", "r2_lead", "r3_lead")
                    for m in v["markets"]]
            self.resolved = state == "post" and bool(allm) and all(
                m.get("result") in ("yes", "no") for m in allm)
        if self.n % 5 == 0 and mk:
            books = {}
            for et, v in mk.items():
                live = [m for m in v["markets"] if 0.02 <= float(m.get("yes_ask_dollars") or 1) <= 0.98]
                live.sort(key=lambda m: -float(m.get("yes_ask_dollars") or 0))
                for m in live[:25]:
                    ob = self.kalshi.get(f"markets/{m['ticker']}/orderbook")
                    if ob:
                        books[m["ticker"]] = ob
            if books:
                write_cache(root / "orderbook" / f"{stamp()}.json.gz", books)
        self.n += 1
        return eid

    def run(self, until_idle_minutes: int = 0):
        while True:
            try:
                eid = self.poll_once()
            except Exception as exc:              # keep recording through transient errors
                print("recorder error:", exc, flush=True)
                eid = "error"
            time.sleep(self.poll if eid else 600)

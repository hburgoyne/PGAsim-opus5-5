"""Live recorder: ESPN leaderboard / hole-by-hole and Kalshi markets for the current PGA Tour
event, saved raw so every session can be replayed exactly.

Layout: data/live/<espn event id>/<kind>/<UTC stamp>.json.gz with kind in
  scoreboard   ESPN scoreboard entry of the event (hole-by-hole), every poll
  leaderboard  ESPN leaderboard (status, tee times, courses), every 5th poll
  kalshi       {event_ticker: [markets with top of book and sizes]} for every open PGA Tour
               winner / round-leader / top-N / make-cut event of the tournament, every poll
  orderbook    {ticker: order book} for the markets priced 2-98c (top 25 by price), every 5th poll

A Kalshi event stays on the poll list after it leaves Kalshi's "open" list until one recording
shows a result for every market (so round and winner settlements are recorded); once the ESPN
event is over, its unsettled Kalshi events are still polled, into that event's folder, for up
to CARRY_HOURS.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from pgasim.http import REPO, Client, write_cache
from pgasim.markets.kalshi import BASE

ESPN = "https://site.api.espn.com/apis/site/v2/sports/golf/pga"
WEB = "https://site.web.api.espn.com/apis/site/v2/sports/golf"
LIVE = REPO / "data" / "live"
SERIES = {"KXPGATOUR": "winner", "KXPGAR1LEAD": "r1_lead", "KXPGAR2LEAD": "r2_lead",
          "KXPGAR3LEAD": "r3_lead", "KXPGATOP5": "top5", "KXPGATOP10": "top10",
          "KXPGATOP20": "top20", "KXPGAMAKECUT": "make_cut"}
KEEP = ("ticker", "yes_sub_title", "yes_bid_dollars", "yes_ask_dollars", "yes_bid_size_fp",
        "yes_ask_size_fp", "last_price_dollars", "volume_fp", "open_interest_fp", "status", "result",
        "settlement_value_dollars")
CARRY_HOURS = 72          # keep polling a finished event's unsettled Kalshi events this long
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
        self.events: dict[str, str] = {}     # kalshi event ticker -> kind (current ESPN event)
        self.eid: str | None = None          # current ESPN event id
        self.done: set[str] = set()          # kalshi events with a result for every market
        self.carry: dict[str, tuple[str, str, datetime]] = {}   # ticker -> (ESPN id, kind, until)

    def current_event(self) -> dict | None:
        """The event in progress, else the next scheduled one (main field first as listed)."""
        d = self.espn.get("scoreboard") or {}
        evs = d.get("events", [])
        for state in ("in", "pre"):
            for e in evs:
                if e["status"]["type"].get("state") == state:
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

    def _markets(self, events: dict[str, str]) -> dict:
        """{event ticker: dict(kind, markets)} for `events`; marks the fully settled ones done."""
        mk = {}
        for et, kind in events.items():
            d = self.kalshi.get("markets", {"event_ticker": et, "limit": 1000}) or {}
            ms = [{k: m.get(k) for k in KEEP} for m in d.get("markets", [])]
            mk[et] = dict(kind=kind, markets=ms)
            if ms and all(m.get("result") in ("yes", "no") for m in ms):
                self.done.add(et)
        return mk

    def _poll_carry(self) -> None:
        """Kalshi events of finished ESPN events with an unsettled one, into their own folders. All
        events of the tournament stay in each recording (LiveFeed.results reads the latest one)
        until every one is settled or CARRY_HOURS have passed."""
        now = datetime.now(timezone.utc)
        by_eid: dict[str, dict[str, str]] = {}
        for et, (eid, kind, until) in self.carry.items():
            if until > now:
                by_eid.setdefault(eid, {})[et] = kind
        by_eid = {e: evs for e, evs in by_eid.items() if any(et not in self.done for et in evs)}
        self.carry = {et: v for et, v in self.carry.items() if v[0] in by_eid}
        for eid, evs in by_eid.items():
            mk = self._markets(evs)
            if mk:
                write_cache(LIVE / eid / "kalshi" / f"{stamp()}.json.gz", mk)

    def poll_once(self) -> str | None:
        ev = self.current_event()
        eid = None if ev is None else str(ev["id"])
        if self.eid is not None and eid != self.eid:
            # the ESPN event is over: keep its unsettled Kalshi events on a separate list
            if any(et not in self.done for et in self.events):
                until = datetime.now(timezone.utc) + timedelta(hours=CARRY_HOURS)
                for et, kind in self.events.items():
                    self.carry[et] = (self.eid, kind, until)
            self.events = {}
        self.eid = eid
        back = {et: v[1] for et, v in self.carry.items() if v[0] == eid}   # the event is back
        if back:
            self.events = {**self.events, **back}
            self.carry = {et: v for et, v in self.carry.items() if v[0] != eid}
        if self.carry:
            self._poll_carry()
        if ev is None:
            return None
        root = LIVE / eid
        write_cache(root / "scoreboard" / f"{stamp()}.json.gz", ev)
        if self.n % 5 == 0:
            lb = self.web.get("leaderboard", {"league": "pga", "event": eid})
            if lb:
                write_cache(root / "leaderboard" / f"{stamp()}.json.gz", lb)
        if self.n % 30 == 0 or not self.events:
            # merge: an event that left Kalshi's open list stays (until the ESPN event is over), so
            # its results are recorded; every recording keeps all of the tournament's events
            found = self.find_kalshi(ev["name"])
            self.events = {**self.events, **{et: k for et, k in found.items() if et not in self.carry}}
        mk = self._markets(self.events)
        if mk:
            write_cache(root / "kalshi" / f"{stamp()}.json.gz", mk)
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

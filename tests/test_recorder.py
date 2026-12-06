"""Recorder keeps a Kalshi event on its poll list until its results are recorded, and keeps a
finished tournament's unsettled events (pgasim/live/recorder.py)."""
from datetime import datetime, timedelta, timezone

import pgasim.live.recorder as R
from pgasim.http import read_cache


class FakeKalshi:
    def __init__(self):
        self.open = {"KXPGAR1LEAD-X": "r1_lead", "KXPGATOUR-X": "winner"}
        self.results = {}                     # event ticker -> result for its markets

    def get(self, path, params=None):
        if path == "events":
            kind = R.SERIES[params["series_ticker"]]
            return {"events": [dict(event_ticker=et, title="Synthetic Open", sub_title="")
                               for et, k in self.open.items() if k == kind]}
        if path == "markets":
            et = params["event_ticker"]
            return {"markets": [dict(ticker=f"{et}-{p}", yes_sub_title=p, yes_ask_dollars="1.00",
                                     result=self.results.get(et, "")) for p in ("A", "B")]}
        return None


class FakeESPN:
    def __init__(self):
        self.ev = {"id": "E1", "name": "Synthetic Open", "status": {"type": {"state": "in"}}}

    def get(self, path, params=None):
        return {"events": [self.ev] if self.ev else []}


def _recorder(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LIVE", tmp_path)
    rec = R.Recorder.__new__(R.Recorder)
    rec.poll, rec.n = 60, 1                   # n = 1: no leaderboard / order book this poll
    rec.espn, rec.web, rec.kalshi = FakeESPN(), FakeESPN(), FakeKalshi()
    rec.events, rec.eid, rec.done, rec.carry = {}, None, set(), {}
    return rec


def _last(tmp_path, eid="E1"):
    return read_cache(sorted((tmp_path / eid / "kalshi").glob("*.json.gz"))[-1])


def test_closed_event_stays_until_results_recorded(tmp_path, monkeypatch):
    rec = _recorder(tmp_path, monkeypatch)
    rec.poll_once()
    assert set(rec.events) == {"KXPGAR1LEAD-X", "KXPGATOUR-X"}
    rec.kalshi.open.pop("KXPGAR1LEAD-X")      # R1 closes: gone from Kalshi's open list
    rec.n = 30                                # list refresh
    rec.poll_once()
    assert "KXPGAR1LEAD-X" in rec.events
    rec.kalshi.results["KXPGAR1LEAD-X"] = "no"
    rec.n = 31
    rec.poll_once()
    assert "KXPGAR1LEAD-X" in rec.done
    ms = _last(tmp_path)["KXPGAR1LEAD-X"]["markets"]
    assert all(m["result"] == "no" for m in ms)             # results were recorded


def test_finished_tournament_events_are_carried_until_settled(tmp_path, monkeypatch):
    rec = _recorder(tmp_path, monkeypatch)
    rec.kalshi.results["KXPGAR1LEAD-X"] = "no"
    rec.poll_once()
    rec.espn.ev = {"id": "E2", "name": "Other Classic", "status": {"type": {"state": "pre"}}}
    rec.kalshi.open = {}
    rec.n = 2
    rec.poll_once()                           # E1 over, its winner event not settled yet
    assert set(rec.carry) == {"KXPGAR1LEAD-X", "KXPGATOUR-X"}
    assert set(_last(tmp_path)) == {"KXPGAR1LEAD-X", "KXPGATOUR-X"}   # every event kept together
    rec.kalshi.results["KXPGATOUR-X"] = "yes"
    rec.poll_once()
    assert _last(tmp_path)["KXPGATOUR-X"]["markets"][0]["result"] == "yes"
    rec.poll_once()
    assert rec.carry == {}                    # all settled: dropped
    # expiry
    rec.carry = {"KXPGAR2LEAD-X": ("E1", "r2_lead", datetime.now(timezone.utc) - timedelta(hours=1))}
    rec.poll_once()
    assert rec.carry == {}

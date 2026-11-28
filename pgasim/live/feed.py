"""Feeds: the tournament state plus market quotes at one moment ("frames"), from history or
from live recordings. The engine (pgasim.live.engine) consumes frames identically from both.

A Frame holds everything the engine may know at `time` and nothing later:
  holes    hole scores completed by `time` (player_id, round, order, hole, strokes, par, done_time)
  rounds   tee times / starting holes published by `time` (R1-R2 always; later rounds 14 h ahead)
  players  player_id, name, alive (still in the event, as could be known at `time`)
  quotes   one row per Kalshi market: kind, round (for round-leader markets), ticker,
           player_id, bid, ask, bid_size, ask_size
"""
from __future__ import annotations

import re
from datetime import datetime
import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pgasim.data.snapshots import EventData, alive_at, hole_times
from pgasim.http import REPO

P = REPO / "data" / "processed"
KIND_ROUND = {"winner": None, "r1_lead": 1, "r2_lead": 2, "r3_lead": 3}


def name_key(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", s.lower())


@dataclass
class EventInfo:
    event_id: str
    name: str
    season: int
    n_rounds: int
    has_cut: bool
    start: pd.Timestamp
    pars: dict = field(default_factory=dict)        # hole number -> par


@dataclass
class Frame:
    time: pd.Timestamp
    event: EventInfo
    holes: pd.DataFrame
    rounds: pd.DataFrame
    players: pd.DataFrame
    quotes: pd.DataFrame
    final: bool = False


class HistoricalFeed:
    """Replays a past event hourly: ESPN holes with estimated completion times, tee times,
    causal alive status, and Kalshi hourly candle closes. Orders fill by the backtest's rule."""

    FILL_SHARE = 0.25

    def __init__(self, event_id: str, kinds=("winner", "r1_lead", "r2_lead", "r3_lead")):
        ev = pd.read_parquet(P / "events.parquet").set_index("event_id").loc[event_id]
        rounds = pd.read_parquet(P / "rounds.parquet")
        rounds = rounds[rounds.event_id == event_id]
        holes = pd.read_parquet(P / "holes.parquet")
        holes = holes[(holes.event_id == event_id)].dropna(subset=["strokes", "par"])
        res = pd.read_parquet(P / "results.parquet")
        res = res[res.event_id == event_id]
        win_id = res.loc[res.position_display == "1", "player_id"].iloc[0]
        reg = rounds[(rounds.is_playoff != True) & rounds.lb_strokes.between(55, 95)]  # noqa: E712
        n_rounds = int(reg[reg.player_id == win_id]["round"].max())
        self.ed = EventData(event_id, hole_times(rounds, holes), res, n_rounds)
        pars = holes.groupby("hole").par.agg(lambda x: int(x.mode().iloc[0])).to_dict()
        self.event = EventInfo(event_id, ev["name"], int(ev.season), n_rounds,
                               bool(res.status.eq("STATUS_CUT").any()), ev.start, pars)
        self.rounds = rounds[(rounds.is_playoff != True)][  # noqa: E712
            ["player_id", "round", "tee_time", "start_hole"]].copy()
        self.res = res
        self._markets(kinds)

    def _markets(self, kinds):
        from pgasim.markets.audit import book_code, match_events
        kmk = pd.read_parquet(P / "kalshi_markets.parquet")
        kev = pd.read_parquet(P / "kalshi_events.parquet")
        ev = pd.read_parquet(P / "events.parquet")
        wm = match_events(kev[kev.kind == "winner"], kmk[kmk.kind == "winner"], ev)
        code = wm.loc[wm.espn_id == self.event.event_id, "event_ticker"]
        self.code = book_code(code.iloc[0]) if len(code) else None
        rows = []
        if self.code:
            from pgasim.names import match
            for kind in kinds:
                mk = kmk[(kmk.kind == kind) & (kmk.event_ticker.map(book_code) == self.code)]
                if mk.empty:
                    continue
                m = match(self.res, mk)
                j = mk[mk.ticker.isin(m)].assign(player_id=lambda d: d.ticker.map(m))
                rows.append(j[["ticker", "player_id", "series", "result"]].assign(kind=kind, round=KIND_ROUND[kind]))
        self.markets = pd.concat(rows) if rows else pd.DataFrame(
            columns=["ticker", "player_id", "series", "result", "kind", "round"])
        tick = self.markets.ticker.tolist()
        series = self.markets.series.unique().tolist()
        if tick:
            c = pd.read_parquet(P / "kalshi_candles_60m.parquet", filters=[("series", "in", series)])
            self.candles = c[c.ticker.isin(tick)].sort_values("time")
        else:
            self.candles = pd.DataFrame(columns=["ticker", "time", "bid_close", "ask_close", "ask_low",
                                                 "bid_high", "volume"])

    def times(self, freq="1h") -> list[pd.Timestamp]:
        a = self.ed.holes.tee_time.min() - pd.Timedelta(hours=2)
        b = self.ed.holes.done_time.max() + pd.Timedelta(hours=1)
        ts = pd.date_range(a.ceil(freq), b, freq=freq)
        dt = self.ed.holes.done_time.sort_values()
        lo, hi = dt.searchsorted(ts - pd.Timedelta(hours=3)), dt.searchsorted(ts + pd.Timedelta(hours=1))
        return [t for t, x, y in zip(ts, lo, hi) if y > x]       # around play only

    def frame(self, t: pd.Timestamp) -> Frame:
        h = self.ed.holes[self.ed.holes.done_time <= t]
        first = self.rounds.groupby("round").tee_time.min()
        known = [r for r in first.index if r <= 2 or t >= first[r] - pd.Timedelta(hours=14)]
        rd = self.rounds[self.rounds["round"].isin(known)]
        alive = alive_at(self.ed, t)
        players = self.res[["player_id", "name"]].assign(alive=self.res.player_id.map(alive).fillna(False).astype(bool))
        q = self.candles[self.candles.time <= t].groupby("ticker").last()
        quotes = self.markets.merge(q[["bid_close", "ask_close"]], left_on="ticker", right_index=True)
        quotes = quotes.rename(columns={"bid_close": "bid", "ask_close": "ask"})
        quotes["bid_size"], quotes["ask_size"] = np.nan, np.nan
        final = t >= self.ed.holes.done_time.max()
        return Frame(t, self.event, h[["player_id", "round", "order", "hole", "strokes", "par", "done_time"]],
                     rd, players, quotes.reset_index(drop=True), final)

    def fillable(self, ticker: str, side: str, action: str, price: float, t0, t1) -> int:
        """Contracts that could have filled between t0 and t1 at `price` (next-hour candle rule)."""
        c = self.candles[(self.candles.ticker == ticker) & (self.candles.time > t0) &
                         (self.candles.time <= t0 + pd.Timedelta(hours=1)) & (self.candles.time <= t1)]
        if c.empty:
            return 0
        r = c.iloc[0]
        if side == "yes":
            ok = (r.ask_low <= price) if action == "buy" else (r.bid_high >= price)
        else:
            ok = (r.bid_high >= 1 - price) if action == "buy" else (r.ask_low <= 1 - price)
        return int(np.floor(self.FILL_SHARE * float(r.volume or 0))) if ok else 0

    def results(self) -> dict:
        """Settlement payout per YES contract for every market."""
        out = {}
        for m in self.markets.itertuples():
            if m.kind == "winner":
                out[m.ticker] = 1.0 if m.result == "yes" else 0.0
        # round leaders: dead heat 1/N from ESPN cumulative scores
        h = self.ed.holes.assign(rel=self.ed.holes.strokes - self.ed.holes.par)
        cum = h.groupby(["player_id", "round"]).agg(rel=("rel", "sum"), n=("rel", "size"))
        cum = cum[cum.n == 18].rel.unstack().cumsum(axis=1, skipna=False)
        for r in (1, 2, 3):
            if r not in cum:
                continue
            fin = cum[r].dropna()
            lead = set(fin[fin == fin.min()].index)
            for m in self.markets[self.markets["round"] == r].itertuples():
                out[m.ticker] = np.floor(100 / len(lead)) / 100 if m.player_id in lead else 0.0
        return out


class LiveFeed:
    """Frames from the recordings of data/live/<event id>/ (pgasim.live.recorder).

    A hole's completion time is the first recording in which its score appears, so live
    timing is observed, not estimated. Orders fill if a later recording within 60 min shows the
    market trading at or through the limit, up to the size displayed there.
    """

    def __init__(self, event_dir):
        from pathlib import Path
        self.dir = Path(event_dir)
        self._seen: dict = {}            # (player, round, order) -> (first seen time, strokes, hole)
        self._parsed: set = set()
        self.event = None
        self._quotes_cache: dict = {}

    @staticmethod
    def _stamp(path) -> pd.Timestamp:
        return pd.Timestamp(datetime.strptime(path.name.split(".")[0], "%Y%m%dT%H%M%SZ"), tz="UTC")

    def _files(self, kind, t=None):
        fs = sorted((self.dir / kind).glob("*.json.gz"))
        return [f for f in fs if t is None or self._stamp(f) <= t]

    def times(self, every=pd.Timedelta(minutes=5)) -> list[pd.Timestamp]:
        ts = [self._stamp(f) for f in self._files("scoreboard")]
        out = []
        for t in ts:
            if not out or t - out[-1] >= every:
                out.append(t)
        return out

    def _update_holes(self, t):
        from pgasim.data.build import _main_competition, _to_par
        from pgasim.http import read_cache
        for f in self._files("scoreboard", t):
            if f in self._parsed:
                continue
            self._parsed.add(f)
            ts = self._stamp(f)
            comp = _main_competition(read_cache(f)) or {}
            for pl in comp.get("competitors", []):
                pid = str(pl.get("id") or (pl.get("athlete") or {}).get("id"))
                for r in pl.get("linescores", []):
                    for k, h in enumerate(r.get("linescores", [])):
                        rel = _to_par((h.get("scoreType") or {}).get("displayValue"))
                        if h.get("value") is None:
                            continue
                        # "OTHER" (triple bogey or worse) has no to-par value: par is filled from
                        # the course in frame(), never dropped (that would understate the score)
                        par = int(h["value"]) - rel if rel is not None else None
                        key = (pid, int(r.get("period", 0)), k + 1)
                        if key not in self._seen:
                            self._seen[key] = (ts, int(h["value"]), int(h.get("period", 0)), par)

    def frame(self, t=None) -> Frame:
        from pgasim.data.build import _main_competition
        from pgasim.http import read_cache
        t = t or pd.Timestamp.now(tz="UTC")
        self._update_holes(t)
        lbs = self._files("leaderboard", t)
        lb = read_cache(lbs[-1]) if lbs else None
        e = (lb or {}).get("events", [{}])[0]
        comp = _main_competition(e) or {}
        tour = e.get("tournament", {})
        players, rounds = [], []
        for pl in comp.get("competitors", []):
            if "athlete" not in pl:
                continue
            pid = str(pl.get("id") or pl["athlete"].get("id"))
            stn = (pl.get("status") or {}).get("type", {}).get("name", "")
            alive = not any(x in stn for x in ("CUT", "WD", "DQ", "WITHDRAW", "DISQUAL"))
            players.append(dict(player_id=pid, name=pl["athlete"].get("displayName"), alive=alive))
            for r in pl.get("linescores", []):
                if r.get("teeTime"):
                    rounds.append(dict(player_id=pid, round=int(r.get("period", 0)),
                                       tee_time=pd.Timestamp(r["teeTime"]), start_hole=np.nan))
        holes = pd.DataFrame([dict(player_id=k[0], round=k[1], order=k[2], hole=v[2], strokes=v[1],
                                   par=v[3], done_time=v[0]) for k, v in self._seen.items() if v[0] <= t],
                             columns=["player_id", "round", "order", "hole", "strokes", "par", "done_time"])
        if len(holes):
            first = holes.sort_values("order").groupby(["player_id", "round"]).hole.first().rename("start_hole")
            rd = pd.DataFrame(rounds)
            if len(rd):
                rd = rd.drop(columns="start_hole").join(first, on=["player_id", "round"])
                rd["start_hole"] = rd.start_hole.fillna(1)
            rounds = rd
        rounds = pd.DataFrame(rounds, columns=["player_id", "round", "tee_time", "start_hole"])
        courses = e.get("courses") or []
        pars = {h["number"]: int(h["shotsToPar"]) for h in (courses[0].get("holes", []) if courses else [])}
        if len(holes) and holes.par.isna().any():
            known = holes.dropna(subset=["par"]).groupby("hole").par.agg(lambda x: x.mode().iloc[0])
            cand = holes.hole.map(pars).fillna(holes.hole.map(known))
            ok = holes.par.isna() & (holes.strokes - cand >= 3)        # as fill_par: "OTHER" only
            holes.loc[ok, "par"] = cand[ok]
            holes = holes.dropna(subset=["par"])
        if self.event is not None and len(self.event.pars) < 18 and len(pars) >= 18:
            self.event.pars = pars           # first leaderboard had no course: take it when it appears
        if self.event is None and e:
            self.event = EventInfo(str(e.get("id")), e.get("name", ""), int(str(e.get("date", "2026"))[:4]),
                                   int(tour.get("numberOfRounds") or 4), bool(tour.get("cutRound")),
                                   pd.Timestamp(e.get("date")), pars)
        pl = pd.DataFrame(players, columns=["player_id", "name", "alive"])
        quotes = self._quotes(t, pl)
        final = (e.get("status", {}).get("type", {}).get("completed", False))
        return Frame(t, self.event, holes, rounds, pl, quotes, bool(final))

    def _quotes(self, t, players: pd.DataFrame) -> pd.DataFrame:
        from pgasim.http import read_cache
        fs = self._files("kalshi", t)
        if not fs:
            return pd.DataFrame(columns=["ticker", "player_id", "kind", "round", "bid", "ask", "bid_size", "ask_size"])
        from pgasim.names import match
        d = read_cache(fs[-1])
        rows = []
        for et, v in d.items():
            mt = match(players, pd.DataFrame(v["markets"], columns=["ticker", "yes_sub_title"]))
            for m in v["markets"]:
                pid = mt.get(m["ticker"])
                if pid is None:
                    continue
                rows.append(dict(ticker=m["ticker"], player_id=pid, kind=v["kind"],
                                 round=KIND_ROUND.get(v["kind"]),
                                 bid=float(m.get("yes_bid_dollars") or 0), ask=float(m.get("yes_ask_dollars") or 1),
                                 bid_size=float(m.get("yes_bid_size_fp") or 0),
                                 ask_size=float(m.get("yes_ask_size_fp") or 0)))
        return pd.DataFrame(rows, columns=["ticker", "player_id", "kind", "round", "bid", "ask",
                                           "bid_size", "ask_size"])

    def fillable(self, ticker, side, action, price, t0, t1) -> int:
        from pgasim.http import read_cache
        for f in self._files("kalshi", t1):
            ts = self._stamp(f)
            if ts <= t0 or ts > t0 + pd.Timedelta(minutes=60):
                continue
            for v in read_cache(f).values():
                for m in v["markets"]:
                    if m["ticker"] != ticker:
                        continue
                    bid = float(m.get("yes_bid_dollars") or 0)
                    ask = float(m.get("yes_ask_dollars") or 1)
                    bs, az = float(m.get("yes_bid_size_fp") or 0), float(m.get("yes_ask_size_fp") or 0)
                    if side == "yes" and action == "buy" and ask <= price:
                        return int(az)
                    if side == "yes" and action == "sell" and bid >= price:
                        return int(bs)
                    if side == "no" and action == "buy" and bid >= 1 - price:
                        return int(bs)
                    if side == "no" and action == "sell" and ask <= 1 - price:
                        return int(az)
        return 0


def _live_results(self) -> dict:
    """Settlement from Kalshi's own market results in the latest recording."""
    from pgasim.http import read_cache
    fs = self._files("kalshi")
    if not fs:
        return {}
    out = {}
    for v in read_cache(fs[-1]).values():
        for m in v["markets"]:
            if m.get("result") in ("yes", "no"):
                out[m["ticker"]] = 1.0 if m["result"] == "yes" else 0.0
    return out


LiveFeed.results = _live_results

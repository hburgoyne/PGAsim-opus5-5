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

import math
import re
from datetime import datetime
import unicodedata
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pgasim.data.snapshots import EventData, alive_at, hole_times
from pgasim.http import REPO
from pgasim.markets.backtest import MIN_VOLUME, fillable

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
    causal alive status, and Kalshi hourly candle closes of markets with > MIN_VOLUME contracts
    traded so far. Orders fill by the backtest's rule (pgasim.markets.backtest.fillable)."""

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
        from pgasim.markets.audit import match_events
        kmk = pd.read_parquet(P / "kalshi_markets.parquet")
        kev = pd.read_parquet(P / "kalshi_events.parquet")
        ev = pd.read_parquet(P / "events.parquet")
        wm = match_events(kev[kev.kind == "winner"], kmk[kmk.kind == "winner"], ev)
        wm = wm[wm.espn_id == self.event.event_id]
        # one winner event per ESPN event (match_events keeps the best); if several ever match,
        # prefer a code that has round-leader markets
        code = wm.event_ticker.str.split("-").str[1]
        rl_codes = set(kmk[kmk.kind.isin(["r1_lead", "r2_lead", "r3_lead"])].event_ticker.str.split("-").str[1])
        order = sorted(range(len(wm)), key=lambda i: code.iloc[i] not in rl_codes)
        self.winner_event = wm.event_ticker.iloc[order[0]] if len(wm) else None
        self.code = code.iloc[order[0]] if len(wm) else None
        rows = []
        self._settlements = {}
        if self.code:
            from pgasim.names import match
            for kind in kinds:
                if kind == "winner":   # by event ticker: codes like "25" are shared by several series
                    mk = kmk[(kmk.kind == kind) & (kmk.event_ticker == self.winner_event)]
                else:
                    mk = kmk[(kmk.kind == kind) & (kmk.event_ticker.str.split("-").str[1] == self.code)]
                if mk.empty:
                    continue
                m = match(self.res, mk)
                j = mk[mk.ticker.isin(m)].assign(player_id=lambda d: d.ticker.map(m))
                rows.append(j[["ticker", "player_id", "series", "result"]].assign(kind=kind, round=KIND_ROUND[kind]))
                if KIND_ROUND[kind] is not None:
                    st = _kalshi_settlement(mk)
                    if st is not None:
                        self._settlements[KIND_ROUND[kind]] = st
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
        """Hourly frames around play, plus the first hour mark at or after each Kalshi round-leader
        settlement (so a round book settles when Kalshi settled it); runs to max(last hole, last
        round-leader settlement) + 1 h."""
        a = self.ed.holes.tee_time.min() - pd.Timedelta(hours=2)
        settle = [ts for ts, _ in self._settlements.values()]
        b = max([self.ed.holes.done_time.max()] + settle) + pd.Timedelta(hours=1)
        ts = pd.date_range(a.ceil(freq), b, freq=freq)
        dt = self.ed.holes.done_time.sort_values()
        lo, hi = dt.searchsorted(ts - pd.Timedelta(hours=3)), dt.searchsorted(ts + pd.Timedelta(hours=1))
        out = {t for t, x, y in zip(ts, lo, hi) if y > x}       # around play only
        out |= {x.ceil(freq) for x in settle if a <= x.ceil(freq) <= b}
        return sorted(out)

    def round_settlement(self, r: int, t: pd.Timestamp | None = None):
        """(time, payouts) of Kalshi's round-r leader settlement: the last settlement_ts of the
        round's markets and each market's settlement value (dead heats included); None if Kalshi
        has no complete settlement for the round (the engine then settles from ESPN scores).
        `t` is ignored: this is the complete historical record, the engine settles only once the
        returned time is <= the frame time, and since this feed has no pending Kalshi settlement
        (kalshi_pending False) a t bound would make it settle from ESPN before Kalshi did."""
        return self._settlements.get(r)

    def frame(self, t: pd.Timestamp) -> Frame:
        h = self.ed.holes[self.ed.holes.done_time <= t]
        first = self.rounds.groupby("round").tee_time.min()
        known = [r for r in first.index if r <= 2 or t >= first[r] - pd.Timedelta(hours=14)]
        rd = self.rounds[self.rounds["round"].isin(known)]
        alive = alive_at(self.ed, t)
        players = self.res[["player_id", "name"]].assign(alive=self.res.player_id.map(alive).fillna(False).astype(bool))
        c = self._candles_cv()
        q = c[c.time <= t].groupby("ticker").last()
        q = q[q.cumvol > MIN_VOLUME]       # H2c: a market counts once > 100 contracts traded by t
        quotes = self.markets.merge(q[["bid_close", "ask_close"]], left_on="ticker", right_index=True)
        quotes = quotes.rename(columns={"bid_close": "bid", "ask_close": "ask"})
        quotes["bid_size"], quotes["ask_size"] = np.nan, np.nan
        final = t >= self.ed.holes.done_time.max()
        return Frame(t, self.event, h[["player_id", "round", "order", "hole", "strokes", "par", "done_time"]],
                     rd, players, quotes.reset_index(drop=True), final)

    def _candles_cv(self) -> pd.DataFrame:
        """Candles with cumulative volume per market through each candle (computed once)."""
        if getattr(self, "_cv", None) is None:
            c = self.candles.sort_values(["ticker", "time"])
            vol = pd.to_numeric(c["volume"], errors="coerce").fillna(0) if "volume" in c else \
                pd.Series(0.0, index=c.index)
            self._cv = c.assign(cumvol=vol.groupby(c["ticker"]).cumsum()).sort_values("time", kind="stable")
            self._by_ticker = {m: g.reset_index(drop=True) for m, g in self._cv.groupby("ticker")}
        return self._cv

    def fillable(self, ticker: str, side: str, action: str, price: float, t0, t1) -> int:
        """Contracts that could have filled between t0 and t1 at `price`: the H2c candle rule shared
        with the backtests (pgasim.markets.backtest.fillable: a trade at or through the limit in the
        first candle after t0, at most FILL_SHARE of min(last hour's, fill hour's volume))."""
        self._candles_cv()
        return fillable(side, action, price, self._by_ticker.get(ticker), t0, t1)

    def results(self) -> dict:
        """Settlement payout per YES contract for every market."""
        out = {}
        for m in self.markets.itertuples():
            if m.kind == "winner":
                out[m.ticker] = 1.0 if m.result == "yes" else 0.0
        # round leaders: dead heat 1/N from ESPN cumulative scores
        h = self.ed.holes.assign(rel=self.ed.holes.strokes - self.ed.holes.par)
        cum = h.groupby(["player_id", "round"]).agg(rel=("rel", "sum"), n=("rel", "size"))
        cum = cum[cum.n == 18].rel.unstack().cumsum(axis=1)
        for r in (1, 2, 3):
            if r not in cum:
                continue
            fin = cum[r].dropna()
            lead = set(fin[fin == fin.min()].index)
            for m in self.markets[self.markets["round"] == r].itertuples():
                out[m.ticker] = np.floor(100 / len(lead)) / 100 if m.player_id in lead else 0.0
        return out


def _kalshi_settlement(mk: pd.DataFrame):
    """(last settlement time, {ticker: YES value}) for one event's markets, or None if any market
    lacks a settlement time or value (Kalshi's settlement_value, else 1 / 0 from its result)."""
    if mk.empty or "settlement_ts" not in mk or mk.settlement_ts.isna().any():
        return None
    val = mk["settlement_value"] if "settlement_value" in mk else pd.Series(np.nan, index=mk.index)
    val = val.fillna(mk.result.map({"yes": 1.0, "no": 0.0}))
    if val.isna().any():
        return None
    return pd.Timestamp(mk.settlement_ts.max()), dict(zip(mk.ticker, val.astype(float)))


class LiveFeed:
    """Frames from the recordings of data/live/<event id>/ (pgasim.live.recorder).

    A hole's completion time is the first recording in which its score appears, so live
    timing is observed, not estimated. Orders fill if a later recording within 60 min shows the
    market trading at or through the limit, up to the size displayed there.
    """
    # Kalshi's round settlement may appear in a later recording: the engine settles from ESPN
    # scores only after SETTLE_WAIT (pgasim.live.engine)
    kalshi_pending = True

    def __init__(self, event_dir):
        from pathlib import Path
        self.dir = Path(event_dir)
        self._seen: dict = {}            # (player, round, order) -> (first seen time, strokes, hole)
        self._parsed: set = set()
        self._par: dict = {}             # hole -> par, from to-par marks seen so far
        self.event = None
        self._quotes_cache: dict = {}
        self._settle_seen: set = set()   # kalshi recordings scanned for round-leader results
        self._round_settled: dict = {}   # round -> (first recording with all results, payouts)

    @staticmethod
    def _stamp(path) -> pd.Timestamp:
        return pd.Timestamp(datetime.strptime(path.name.split(".")[0], "%Y%m%dT%H%M%SZ"), tz="UTC")

    def _files(self, kind, t=None):
        fs = sorted((self.dir / kind).glob("*.json.gz"))
        return [f for f in fs if t is None or self._stamp(f) <= t]

    def times(self, every=pd.Timedelta(minutes=5), carry_every=pd.Timedelta(hours=1)) -> list[pd.Timestamp]:
        """Frame times: scoreboard recordings thinned to `every`, then the Kalshi recordings made
        after the last scoreboard (the recorder keeps polling unsettled Kalshi events of a finished
        event, CARRY_HOURS) thinned to `carry_every`, so a settlement recorded then still reaches
        the engine (at most `carry_every` after it was recorded)."""
        ts = [self._stamp(f) for f in self._files("scoreboard")]
        out = []
        for t in ts:
            if not out or t - out[-1] >= every:
                out.append(t)
        last = ts[-1] if ts else None
        carry = [self._stamp(f) for f in self._files("kalshi")]
        carry = [t for t in carry if last is None or t > last]
        # the last Kalshi recording is always kept (a settlement may first appear in it)
        for i, t in enumerate(carry):
            if not out or t - out[-1] >= carry_every or i == len(carry) - 1:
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
            # par per hole from any player's to-par mark: ESPN marks big numbers (e.g. an 11 on a
            # par 5 at the 2026 Hero) "OTHER" instead of a to-par value, so derive those from par
            for pl in comp.get("competitors", []):
                for r in pl.get("linescores", []):
                    for h in r.get("linescores", []):
                        rel = _to_par((h.get("scoreType") or {}).get("displayValue"))
                        if h.get("value") is not None and rel is not None and h.get("period"):
                            self._par[int(h["period"])] = int(h["value"]) - rel
            for pl in comp.get("competitors", []):
                pid = str(pl.get("id") or (pl.get("athlete") or {}).get("id"))
                for r in pl.get("linescores", []):
                    for k, h in enumerate(r.get("linescores", [])):
                        rel = _to_par((h.get("scoreType") or {}).get("displayValue"))
                        if rel is None and h.get("value") is not None and int(h.get("period") or 0) in self._par:
                            rel = int(h["value"]) - self._par[int(h["period"])]
                        if h.get("value") is None or rel is None:
                            continue
                        key = (pid, int(r.get("period", 0)), k + 1)
                        val = (int(h["value"]), int(h.get("period", 0)), int(h["value"]) - rel)
                        if key not in self._seen:
                            self._seen[key] = (ts, *val)
                        elif self._seen[key][1:] != val:     # ESPN corrected the score: keep the time
                            self._seen[key] = (self._seen[key][0], *val)

    def frame(self, t=None) -> Frame:
        from pgasim.data.build import _main_competition
        from pgasim.http import read_cache
        t = t or pd.Timestamp.now(tz="UTC")
        self._update_holes(t)
        lbs = self._files("leaderboard", t)
        # newest leaderboard with each player listed once (one 2026 Hero response repeated a player
        # in place of three others); fall back up to 5 polls
        for f in reversed(lbs[-6:]):
            lb = read_cache(f)
            e = (lb or {}).get("events", [{}])[0]
            comp = _main_competition(e) or {}
            ids = [str(pl.get("id") or pl["athlete"].get("id")) for pl in comp.get("competitors", [])
                   if "athlete" in pl]
            if len(ids) == len(set(ids)):
                break
        else:
            lb, e, comp = None, {}, {}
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
        # ESPN occasionally lists a round twice for a player (seen at the 2026 Hero); keep the first
        rounds = pd.DataFrame(rounds, columns=["player_id", "round", "tee_time", "start_hole"]) \
            .drop_duplicates(["player_id", "round"])
        courses = e.get("courses") or []
        pars = {h["number"]: int(h["shotsToPar"]) for h in (courses[0].get("holes", []) if courses else [])}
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
        return pd.DataFrame(rows)

    def round_settlement(self, r: int, t: pd.Timestamp | None = None):
        """(time, payouts) from the first recording in which every market of the round-r leader
        event has a result (Kalshi's settlement value if recorded; else YES 1 / 0, dead heats
        1/N rounded down to the cent); None if no such recording yet (the engine then settles
        from ESPN scores once SETTLE_WAIT has passed since ESPN showed the round complete). Only
        recordings stamped at or before `t` are read (replay sees what the live run saw at t; t
        must not decrease between calls); each recording is read once."""
        from pgasim.http import read_cache
        if r in self._round_settled:
            return self._round_settled[r]
        for f in self._files("kalshi", t):
            if f in self._settle_seen:
                continue
            self._settle_seen.add(f)
            for v in (read_cache(f) or {}).values():
                rr = KIND_ROUND.get(v.get("kind"))
                ms = v.get("markets") or []
                if rr is None or rr in self._round_settled or not ms:
                    continue
                if not all(m.get("result") in ("yes", "no") for m in ms):
                    continue
                n_yes = sum(m["result"] == "yes" for m in ms)
                pay = {}
                for m in ms:
                    sv = m.get("settlement_value_dollars")
                    if sv not in (None, ""):
                        pay[m["ticker"]] = float(sv)
                    else:
                        pay[m["ticker"]] = math.floor(100 / max(1, n_yes) + 1e-9) / 100 \
                            if m["result"] == "yes" else 0.0
                self._round_settled[rr] = (self._stamp(f), pay)
            if r in self._round_settled:
                break
        return self._round_settled.get(r)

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

"""Round-book settlement at Kalshi's time and values, and the account-level MAX_DEPLOYED cap
(pgasim/live/engine.py: Engine.step settlement, Account, _decide room, _check_exposure)."""
import numpy as np
import pandas as pd
import pytest

from pgasim.http import write_cache
from pgasim.live.engine import Account, Engine
from pgasim.live.feed import EventInfo, Frame, LiveFeed
from pgasim.markets.backtest import MAX_DEPLOYED, fee

T0 = pd.Timestamp("2026-07-02 12:00", tz="UTC")
H = pd.Timedelta(hours=1)
IDS = ["A", "B", "C", "D", "E", "F"]
QCOLS = ["ticker", "player_id", "kind", "round", "bid", "ask", "bid_size", "ask_size"]


class FakeFeed:
    """R1 of a 6-player event: everyone has finished 18 holes except F (alive, 17 holes), as when
    ESPN has not posted a last hole. A and B tie for the lead at -2."""

    def __init__(self, settlement=None, f_holes=17):
        self.event = EventInfo("X", "Synthetic Open", 2026, 4, False, T0, {h: 4 for h in range(1, 19)})
        self.settlement = settlement
        rows = []
        for i, pid in enumerate(IDS):
            n = f_holes if pid == "F" else 18
            for k in range(1, n + 1):
                strokes = 4 - (1 if pid in ("A", "B") and k <= 2 else 0) + (1 if pid in ("E", "F") and k == 1 else 0)
                rows.append(dict(player_id=pid, round=1, order=k, hole=k, strokes=strokes, par=4,
                                 done_time=T0 + pd.Timedelta(minutes=10 * k)))
        self.holes = pd.DataFrame(rows)
        self.rounds = pd.DataFrame(dict(player_id=IDS, round=1, tee_time=T0, start_hole=1))
        self.players = pd.DataFrame(dict(player_id=IDS, name=[f"Player {p}" for p in IDS], alive=True))
        self.quotes = pd.DataFrame(dict(ticker=[f"R1-{p}" for p in IDS[:4]], player_id=IDS[:4], kind="r1_lead",
                                        round=1, bid=0.3, ask=0.32, bid_size=np.nan, ask_size=np.nan))

    def frame(self, t):
        return Frame(t, self.event, self.holes[self.holes.done_time <= t], self.rounds, self.players,
                     self.quotes, False)

    def fillable(self, *a):
        return 10 ** 6

    def round_settlement(self, r, t=None):
        return self.settlement if r == 1 else None


def ratings():
    return pd.DataFrame(dict(pre=0.0, pre_w=50.0), index=pd.Index(IDS, name="player_id"))


def test_round_book_settles_at_kalshi_time_with_kalshi_values():
    ts = T0 + pd.Timedelta(hours=4, minutes=30)
    feed = FakeFeed(settlement=(ts, {"R1-A": 0.5, "R1-B": 0.5, "R1-C": 0.0, "R1-D": 0.0}))
    eng = Engine(feed, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 4 * H))
    assert "R1" not in eng.s.settled                  # Kalshi has not settled yet
    eng.step(feed.frame(T0 + 5 * H))                  # F still shows 17 holes on ESPN
    st = eng.s.settled["R1"]
    assert st["source"] == "kalshi" and pd.Timestamp(st["t"]) == T0 + 5 * H
    assert st["pnl"] == pytest.approx(10 * 0.5 - 10 * 0.30 - fee(0.30, 10))


def test_espn_rule_waits_for_every_alive_player_without_kalshi():
    feed = FakeFeed(settlement=None)
    eng = Engine(feed, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 5 * H))
    assert "R1" not in eng.s.settled                  # F has 17 holes: ESPN rule waits
    full = FakeFeed(settlement=None, f_holes=18)
    eng = Engine(full, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(full.frame(T0 + 5 * H))
    st = eng.s.settled["R1"]
    assert st["source"] == "espn"
    assert st["pnl"] == pytest.approx(10 * 0.5 - 10 * 0.30 - fee(0.30, 10))   # A, B dead heat: 1/2


def _decision_inputs():
    q = pd.DataFrame(dict(player_id=IDS, ticker=[f"M-{p}" for p in IDS], bid=0.04, ask=0.05))
    p = pd.Series([0.45, 0.45, 0.025, 0.025, 0.025, 0.025], index=IDS)
    return q, p, {i: i for i in IDS}


def test_account_cap_holds_when_two_books_order_in_the_same_hour():
    q, p, names = _decision_inputs()
    # without an account each engine sizes on its own $1,000: the two books together would deploy
    # far more than 50 % of one bankroll
    solo = [Engine(FakeFeed(), ratings(), n_sims=10) for _ in range(2)]
    for e in solo:
        e._decide("R1", T0, q, p, names, "R1")
    solo_total = sum(o.n * o.price for e in solo for o in e.s.orders)
    assert solo_total > 0.4 * 1000

    acc = Account(1000.0)
    e1, e2 = (Engine(FakeFeed(), ratings(), n_sims=10, account=acc) for _ in range(2))
    e1._book("R2").trade(T0 - H, "M-C", "yes", "buy", 2000, 0.10)      # an unsettled book: $214
    e1.s.books["R2"].bankroll = 1000.0
    e1._decide("R1", T0, q, p, names, "R1")
    e2._decide("R1", T0, q, p, names, "R1")
    assert acc.open_cost() <= MAX_DEPLOYED * acc.bank + 1e-6        # pending buys count against room
    for e in (e1, e2):
        e._fill_orders(T0 + H)                                        # asserts the cap after fills
    n = sum(1 for b in acc.open_books() for r in b.ledger if r[3] == "buy")
    assert acc.open_cost(pending=False) <= MAX_DEPLOYED * acc.bank + 0.01 * n + 1e-6
    assert sum(e.s.books["R1"].cost for e in (e1, e2)) < solo_total


def test_account_settlement_credits_the_shared_bank():
    acc = Account(1000.0)
    ts = T0 + 2 * H
    feed = FakeFeed(settlement=(ts, {"R1-A": 1.0, "R1-B": 0.0, "R1-C": 0.0, "R1-D": 0.0}))
    eng = Engine(feed, ratings(), n_sims=50, account=acc)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 3 * H))
    st = eng.s.settled["R1"]
    pnl = 10 - 3.0 - fee(0.30, 10)
    assert acc.bank == pytest.approx(1000 + pnl)
    assert st["R_acc"] == pytest.approx(pnl / 1000)
    assert st["yes_pnl"] + st["no_pnl"] == pytest.approx(pnl)


def test_live_feed_round_settlement_from_recordings(tmp_path):
    def rec(stamp, results):
        ms = [dict(ticker=f"R1-{p}", result=r, settlement_value_dollars=None) for p, r in results.items()]
        write_cache(tmp_path / "kalshi" / f"{stamp}.json.gz", {"KXPGAR1LEAD-X": dict(kind="r1_lead", markets=ms)})
    rec("20260702T200000Z", {"A": "", "B": "", "C": ""})
    rec("20260702T201000Z", {"A": "yes", "B": "yes", "C": ""})       # not every market settled yet
    rec("20260702T202000Z", {"A": "yes", "B": "yes", "C": "no"})
    feed = LiveFeed(tmp_path)
    ts, pay = feed.round_settlement(1)
    assert ts == pd.Timestamp("2026-07-02 20:20", tz="UTC")
    assert pay == {"R1-A": 0.5, "R1-B": 0.5, "R1-C": 0.0}           # dead heat 1/2
    assert feed.round_settlement(2) is None


def test_live_feed_round_settlement_reads_only_recordings_up_to_t(tmp_path):
    # replay must not see a Kalshi result recorded after the frame time (N4)
    ms = [dict(ticker=f"R1-{p}", result=r, settlement_value_dollars=None) for p, r in (("A", "yes"), ("B", "no"))]
    write_cache(tmp_path / "kalshi" / "20260702T202000Z.json.gz", {"KXPGAR1LEAD-X": dict(kind="r1_lead", markets=ms)})
    feed = LiveFeed(tmp_path)
    assert feed.round_settlement(1, pd.Timestamp("2026-07-02 20:19", tz="UTC")) is None
    ts, pay = feed.round_settlement(1, pd.Timestamp("2026-07-02 20:20", tz="UTC"))
    assert ts == pd.Timestamp("2026-07-02 20:20", tz="UTC") and pay == {"R1-A": 1.0, "R1-B": 0.0}


def test_live_feed_times_include_kalshi_carry_recordings(tmp_path):
    # Kalshi recordings after the last scoreboard (CARRY_HOURS) get frames, thinned to 1 h (N5)
    write_cache(tmp_path / "scoreboard" / "20260702T200000Z.json.gz", {})
    write_cache(tmp_path / "scoreboard" / "20260702T200100Z.json.gz", {})
    for stamp in ("20260702T200105Z", "20260702T203000Z", "20260702T210500Z", "20260702T211000Z",
                  "20260703T020000Z"):
        write_cache(tmp_path / "kalshi" / f"{stamp}.json.gz", {})
    ts = LiveFeed(tmp_path).times()
    utc = lambda s: pd.Timestamp(s, tz="UTC")
    assert ts == [utc("2026-07-02 20:00"), utc("2026-07-02 21:05"), utc("2026-07-03 02:00")]


class LiveLikeFeed(FakeFeed):
    """A feed whose Kalshi settlement may still arrive (as LiveFeed): settlement appears at `ts`."""
    kalshi_pending = True

    def __init__(self, ts=None, pay=None):
        super().__init__(settlement=None, f_holes=18)
        self.ts, self.pay = ts, pay

    def round_settlement(self, r, t=None):
        return None   # replaced per test


def test_live_waits_for_kalshi_then_settles_from_kalshi():
    from pgasim.live.engine import SETTLE_WAIT
    feed = LiveLikeFeed()
    pay = {"R1-A": 1.0, "R1-B": 0.0, "R1-C": 0.0, "R1-D": 0.0}
    feed.round_settlement = lambda r, t=None: None
    eng = Engine(feed, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 4 * H))                       # ESPN complete, no Kalshi result yet
    assert "R1" not in eng.s.settled
    eng.step(feed.frame(T0 + 5 * H))
    assert "R1" not in eng.s.settled                       # still waiting (1 h < SETTLE_WAIT)
    feed.round_settlement = lambda r, t=None: (T0 + 6 * H, pay) if r == 1 else None
    eng.step(feed.frame(T0 + 7 * H))
    st = eng.s.settled["R1"]
    assert st["source"] == "kalshi"
    assert st["pnl"] == pytest.approx(10 - 3.0 - fee(0.30, 10))   # Kalshi's value, not the dead heat
    assert SETTLE_WAIT > 3 * H


def test_live_falls_back_to_espn_after_the_wait():
    from pgasim.live.engine import SETTLE_WAIT
    feed = LiveLikeFeed()
    feed.round_settlement = lambda r, t=None: None
    eng = Engine(feed, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 4 * H))
    eng.step(feed.frame(T0 + 4 * H + SETTLE_WAIT - H))
    assert "R1" not in eng.s.settled
    eng.step(feed.frame(T0 + 4 * H + SETTLE_WAIT))
    st = eng.s.settled["R1"]
    assert st["source"] == "espn-timeout"
    assert st["pnl"] == pytest.approx(10 * 0.5 - 10 * 0.30 - fee(0.30, 10))   # A, B dead heat


def test_replay_falls_back_to_espn_when_kalshi_result_comes_after_the_wait():
    # a Kalshi result recorded later than SETTLE_WAIT after ESPN completion: the live run would
    # have settled from ESPN at the timeout, so a t-bounded replay must too (N4)
    from pgasim.live.engine import SETTLE_WAIT
    feed = LiveLikeFeed()
    late = T0 + 4 * H + SETTLE_WAIT + 2 * H
    pay = {"R1-A": 1.0, "R1-B": 0.0, "R1-C": 0.0, "R1-D": 0.0}
    # without t (the old, unbounded LiveFeed) the future result would be returned and block the fallback
    feed.round_settlement = lambda r, t=None: (late, pay) if r == 1 and (t is None or t >= late) else None
    eng = Engine(feed, ratings(), n_sims=50)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 10, 0.30)
    eng.step(feed.frame(T0 + 4 * H))
    eng.step(feed.frame(T0 + 4 * H + SETTLE_WAIT))
    assert eng.s.settled["R1"]["source"] == "espn-timeout"


def test_default_engine_cap_counts_other_open_round_books_and_pending_buys():
    q, p, names = _decision_inputs()
    eng = Engine(FakeFeed(), ratings(), n_sims=10)
    eng._book("R1").trade(T0 - H, "M-C", "yes", "buy", 3700, 0.10)       # R1 unsettled: ~$394
    r1 = eng.s.books["R1"].cost
    assert 0.35 * 1000 < r1 < MAX_DEPLOYED * 1000
    eng._decide("R2", T0, q, p, names, "R2")
    notional = sum(o.n * (o.price + 0.07 * o.price * (1 - o.price)) for o in eng.s.orders)
    assert 0 < notional <= MAX_DEPLOYED * 1000 - r1 + 1e-6
    # a second decision with those buys pending adds nothing beyond the cap
    n_before = len(eng.s.orders)
    eng.last_decision.clear()
    eng._decide("R3", T0, q, p, names, "R3")
    total = r1 + sum(o.n * (o.price + 0.07 * o.price * (1 - o.price)) for o in eng.s.orders)
    assert total <= MAX_DEPLOYED * 1000 + 1e-6
    eng._fill_orders(T0 + H)                                             # asserts across books
    n = sum(1 for k, b in eng.s.books.items() for r in b.ledger if r[3] == "buy")
    assert eng._open_round_cost(pending=False) <= MAX_DEPLOYED * 1000 + 0.01 * n + 1e-6
    assert n_before > 0


def test_default_cap_survives_a_losing_settlement_and_ignores_the_winner_book():
    q, p, names = _decision_inputs()
    ts = T0 + 2 * H
    feed = FakeFeed(settlement=(ts, {"R1-A": 0.0, "R1-B": 1.0, "R1-C": 0.0, "R1-D": 0.0}))
    eng = Engine(feed, ratings(), n_sims=10)
    eng._book("R1").trade(T0, "R1-A", "yes", "buy", 1000, 0.25)          # loses ~$263
    eng._decide("R2", T0, q, p, names, "R2")
    eng._fill_orders(T0 + H)
    eng._book("W").trade(T0, "W-A", "yes", "buy", 1500, 0.30)            # shadow book: own cap
    eng.step(feed.frame(T0 + 3 * H))                                     # R1 settles at a loss
    assert eng.s.settled["R1"]["pnl"] < 0
    eng._check_exposure()                                                # still holds


def test_fixed_engine_caps_each_round_book_on_its_own():
    """scripts.build_season.FixedEngine matches the backtests' unit (run_round): an unsettled R1
    book does not reduce R2's room; each round book has its own MAX_DEPLOYED x $1,000."""
    from scripts.build_season import START, FixedEngine
    q, p, names = _decision_inputs()
    eng = FixedEngine(FakeFeed(), ratings(), n_sims=10, bankroll=START)
    eng._book("R1").trade(T0 - H, "M-C", "yes", "buy", 3700, 0.10)       # R1 unsettled: ~$394
    r1 = eng.s.books["R1"].cost
    eng._decide("R2", T0, q, p, names, "R2")
    notional = sum(o.n * (o.price + 0.07 * o.price * (1 - o.price)) for o in eng.s.orders)
    assert MAX_DEPLOYED * START - r1 < notional <= MAX_DEPLOYED * START + 1e-6
    eng._fill_orders(T0 + H)                                             # per-book exposure check
    assert eng.s.books["R2"].cost <= MAX_DEPLOYED * START + 0.01 * len(eng.s.books["R2"].ledger)
    assert eng._open_round_cost(pending=False) > MAX_DEPLOYED * START    # together above one cap

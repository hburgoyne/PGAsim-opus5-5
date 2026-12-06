"""Execution and universe rules of the H2c correction (pgasim/markets/backtest.py,
scripts/backtest_round_leader.py, HistoricalFeed.fillable, Engine.market_probs / blend)."""
import numpy as np
import pandas as pd
import pytest

import pgasim.markets.backtest as BT
from pgasim.live.engine import Engine
from pgasim.live.feed import HistoricalFeed
from pgasim.markets.backtest import Book, fill_cap, fill_candles, fill_ok, fill_price, fillable
from scripts.backtest_round_leader import run_round, signals

T0 = pd.Timestamp("2026-07-02 12:00", tz="UTC")
H = pd.Timedelta(hours=1)


def cand(**kw):
    base = dict(volume=100.0, price_low=0.10, price_high=0.12, ask_low=0.10, bid_high=0.12)
    base.update(kw)
    return pd.Series(base)


def test_fill_needs_a_trade_at_or_through_the_limit():
    # the quoted ask touched the limit but no trade happened at it: no fill (the pre-H2c rule filled)
    assert not fill_ok("yes", "buy", 0.10, cand(ask_low=0.10, price_low=0.11))
    assert fill_ok("yes", "buy", 0.10, cand(price_low=0.10))
    assert fill_ok("yes", "buy", 0.10, cand(price_low=0.09))
    assert not fill_ok("yes", "buy", 0.10, cand(price_low=0.09, volume=0.0))
    assert not fill_ok("yes", "buy", 0.10, cand(price_low=np.nan))
    assert not fill_ok("yes", "buy", 0.10, None)
    # YES sell needs a trade at or above the limit
    assert fill_ok("yes", "sell", 0.12, cand(price_high=0.12))
    assert not fill_ok("yes", "sell", 0.13, cand(price_high=0.12))


def test_no_side_is_symmetric_in_yes_terms():
    # NO buy at 0.88 = YES sell at 0.12: needs a YES trade >= 0.12
    assert fill_ok("no", "buy", 0.88, cand(price_high=0.12))
    assert not fill_ok("no", "buy", 0.88, cand(price_high=0.11))
    # NO sell at 0.90 = YES buy at 0.10: needs a YES trade <= 0.10
    assert fill_ok("no", "sell", 0.90, cand(price_low=0.10))
    assert not fill_ok("no", "sell", 0.90, cand(price_low=0.11))


def test_strict_sensitivity_and_slippage():
    assert not fill_ok("yes", "buy", 0.10, cand(price_low=0.10), rule="strict")
    assert fill_ok("yes", "buy", 0.10, cand(price_low=0.09), rule="strict")
    assert fill_price("buy", 0.10, 0.01) == pytest.approx(0.11)
    assert fill_price("sell", 0.10, 0.01) == pytest.approx(0.09)
    assert fill_price("buy", 0.99, 0.01) == 0.99
    assert fill_price("buy", 0.10) == 0.10            # default: no slippage


def test_cap_uses_min_of_previous_and_fill_hour():
    assert fill_cap(40, 400) == 10
    assert fill_cap(400, 40) == 10
    assert fill_cap(0, 400) == 0
    assert fill_cap(None, 400) == 0                   # no candle in the last hour
    assert fill_cap(np.nan, 400) == 0


def _candles(ticker="M"):
    # previous hour (ends at T0): 40 contracts; fill hour (ends T0+1h): 400, traded down to 9c
    return pd.DataFrame(dict(ticker=ticker, time=[T0 - H, T0, T0 + H, T0 + 2 * H],
                             volume=[0.0, 40.0, 400.0, 1000.0], price_low=[np.nan, 0.12, 0.09, 0.01],
                             price_high=[np.nan, 0.13, 0.11, 0.20], ask_low=[0.2, 0.12, 0.09, 0.01],
                             bid_high=[0.1, 0.11, 0.10, 0.20], bid_close=[0.1, 0.11, 0.10, 0.01],
                             ask_close=[0.2, 0.12, 0.11, 0.02]))


def test_fill_candle_window():
    c = _candles()
    prev, nxt = fill_candles(c, T0)
    assert prev.time == T0 and nxt.time == T0 + H
    assert fill_candles(c, T0, T0 + pd.Timedelta(minutes=30))[1] is None     # fill hour not over yet


def test_off_hour_decision_uses_a_candle_starting_after_it():
    c = _candles()
    t0 = T0 + pd.Timedelta(minutes=30)                 # 12:30: the candle ending 13:00 began at 12:00
    prev, nxt = fill_candles(c, t0)
    assert nxt.time == T0 + 2 * H                      # the candle ending 14:00 (13:00-14:00)
    assert prev.time == T0 and prev.time <= t0         # V_prev only from a candle ending <= t0
    assert fill_candles(c, t0, T0 + H + pd.Timedelta(minutes=30))[1] is None   # not over by t1
    # the 13:00 candle traded at 9c, but it began before the order: no fill at 9c-10c from it
    assert fillable("yes", "buy", 0.10, c, t0) == 10   # 14:00 candle traded down to 1c; cap min(40, 1000)
    assert fillable("yes", "buy", 0.10, c.iloc[:3], t0) == 0
    assert fillable("yes", "buy", 0.10, c, T0) == 10                          # 25 % of min(40, 400)
    assert fillable("yes", "buy", 0.08, c, T0) == 0


def test_backtest_and_historical_feed_agree():
    c = _candles()
    feed = HistoricalFeed.__new__(HistoricalFeed)
    feed.candles = c
    for side, action, price in [("yes", "buy", 0.10), ("yes", "buy", 0.08), ("yes", "sell", 0.11),
                                ("no", "buy", 0.89), ("no", "buy", 0.80), ("no", "sell", 0.91)]:
        for t0 in (T0 - H, T0, T0 + pd.Timedelta(minutes=30)):
            assert feed.fillable("M", side, action, price, t0, t0 + 2 * H) == fillable(side, action, price, c, t0)
    assert feed.fillable("M", "yes", "buy", 0.10, T0, T0 + H) == 10
    assert feed.fillable("X", "yes", "buy", 0.10, T0, T0 + H) == 0


def test_netting_yes_against_no():
    b = Book(1000.0)
    b.trade(T0, "M", "yes", "buy", 10, 0.30)
    b.trade(T0, "M", "no", "buy", 4, 0.60)
    assert b.yes["M"] == 6 and b.no["M"] == 0
    assert b.ledger[-1][2:5] == ("pair", "redeem", 4)
    paid = 10 * 0.30 + BT.fee(0.30, 10) + 4 * 0.60 + BT.fee(0.60, 4)
    assert b.cash == pytest.approx(1000.0 - paid + 4)
    for pay in (1.0, 0.0, 0.5):
        x = Book(1000.0)
        x.trade(T0, "M", "yes", "buy", 10, 0.30)
        x.trade(T0, "M", "no", "buy", 4, 0.60)
        x.settle({"M": pay})
        # same money as holding 10 YES + 4 NO to settlement
        assert x.cash == pytest.approx(1000.0 - paid + 10 * pay + 4 * (1 - pay))
        assert 1000.0 + sum(r[-1] for r in x.ledger) == pytest.approx(x.cash)    # ledger reconciles
        side = BT.side_pnl(x.ledger)      # redeemed pairs half to each side; yes + no = total (N7)
        assert side["pair"] == pytest.approx(4.0)
        assert side["yes"] + side["no"] == pytest.approx(x.cash - 1000.0)


def test_book_cost_is_net_cash_outlay():
    b = Book(1000.0)
    b.trade(T0, "M", "yes", "buy", 10, 0.60)
    b.trade(T0, "M", "no", "buy", 4, 0.45)          # 4 pairs redeemed for $4
    b.trade(T0, "N", "yes", "buy", 20, 0.20)
    b.trade(T0, "N", "yes", "sell", 5, 0.25)        # the sell fee stays in the outlay
    assert b.cost > 0
    assert b.cost == pytest.approx(b.bankroll - b.cash)


def test_signals_independent_of_index_labels():
    d, c = _panel()
    base = signals(d, candles=c).sort_values(["time", "player_id"]).cumvol.to_numpy()
    named = d.copy()
    named.index = pd.Index(np.arange(len(d)) + 100, name="row")
    dup = d.copy()
    dup.index = [0] * len(d)                           # duplicated labels
    col = d.assign(index=-1)                           # a column called "index"
    for x in (named, dup, col):
        got = signals(x, candles=c).sort_values(["time", "player_id"]).cumvol.to_numpy()
        assert np.allclose(got, base)


def test_winner_panel_feeds_signals():
    """scripts.backtest_winner.panel() carries every column signals() reads (it once dropped
    `mid`, an AttributeError in the H3c backtest and explore_side_split's winner path)."""
    from scripts import backtest_winner as h3
    d = h3.panel()
    assert {"mid", "mkt", "ticker", "alive", "p", "target", "season"} <= set(d.columns)
    e = d[d.event_id == d[d.season == 2026].event_id.iloc[0]]
    s = signals(e, h3.W_BLEND, h3.K_SHARP)
    assert (s.mkt > 0).any()
    a = s[s.alive.astype(bool)].groupby("time")
    assert np.allclose(a.blend.sum() + a.U.first(), 1.0)


def _q(rows):
    return pd.DataFrame(rows, columns=["ticker", "player_id", "bid", "ask"])


def test_market_probs_no_ask_rule():
    others = [(f"T{i}", f"p{i}", 0.01, 0.02) for i in range(6)]
    alive = pd.Series(True, index=["A"] + [f"p{i}" for i in range(6)])
    m = Engine.market_probs(_q([("TA", "A", 0.97, 1.00)] + others), alive)
    assert "A" in m.index and m["A"] > 0.9                         # near-certain leader kept
    assert "A" not in Engine.market_probs(_q([("TA", "A", 0.01, 1.00)] + others), alive).index
    assert "A" not in Engine.market_probs(_q([("TA", "A", 0.0, 1.00)] + others), alive).index
    assert "A" in Engine.market_probs(_q([("TA", "A", 0.97, np.nan)] + others), alive).index


def test_blend_keeps_unquoted_mass():
    alive = pd.Series(True, index=list("ABCD"))
    model = pd.Series([0.5, 0.3, 0.1, 0.1], index=list("ABCD"))
    mkt = pd.Series([0.6, 0.3, 0.1], index=list("ABC"))           # D has no usable quote
    b = Engine.blend(mkt, model, 0.6, alive)
    assert b.sum() == pytest.approx(0.9)
    b = Engine.blend(mkt, model, 0.6, alive.mask(alive.index == "D", False))   # D is out
    assert b.sum() == pytest.approx(1.0)


def _panel(cumvol_cross_after=True):
    """One event-round, 7 players, two decision times. Player G's market crosses 100 contracts
    only after the first time; player H has no market (model p = 0.1)."""
    t1, t2 = T0, T0 + H
    rows = []
    for t in (t1, t2):
        for i, pid in enumerate("ABCDEFG"):
            rows.append(dict(event_id="e", target=1, time=t, player_id=pid, p=0.9 / 7, y=float(pid == "A"),
                             alive=True, mid=0.12, mkt=0.12, ticker=f"K-{pid}"))
        rows.append(dict(event_id="e", target=1, time=t, player_id="H", p=0.1, y=0.0, alive=True,
                         mid=np.nan, mkt=0.0, ticker=None))
    d = pd.DataFrame(rows)
    c = []
    for pid in "ABCDEFG":
        vol = [60.0, 200.0] if pid == "G" else [500.0, 500.0]       # G: 60 by t1, 260 by t2
        for k, t in enumerate((t1, t2)):
            c.append(dict(ticker=f"K-{pid}", time=t, volume=vol[k]))
    return d, pd.DataFrame(c)


def test_universe_is_causal_and_unquoted_mass_is_kept():
    d, c = _panel()
    s = signals(d, candles=c)
    a = s[s.time == T0]
    assert a.loc[a.player_id == "G", "blend"].iloc[0] == 0 or np.isnan(a.loc[a.player_id == "G", "blend"].iloc[0])
    # at t1: G (<= 100 traded so far) and H are outside the usable set
    assert a.U.iloc[0] == pytest.approx(0.1 + 0.9 / 7)
    assert a.blend.sum() == pytest.approx(1 - (0.1 + 0.9 / 7))
    b = s[s.time == T0 + H]
    assert b.loc[b.player_id == "G", "blend"].iloc[0] > 0           # crossed 100 by t2
    assert b.U.iloc[0] == pytest.approx(0.1)
    assert b.blend.sum() == pytest.approx(0.9)
    for col in ("market", "sim", "sharpened"):
        assert b[col].sum() == pytest.approx(0.9)
    # pre-H2c behaviour still available
    old = signals(d, min_volume=None, keep_mass=False)
    assert old[old.time == T0].blend.sum() == pytest.approx(1.0)


def test_historical_frame_drops_thin_markets():
    feed = HistoricalFeed.__new__(HistoricalFeed)
    feed.candles = pd.DataFrame(dict(ticker=["A", "A", "B", "B"], time=[T0, T0 + H, T0, T0 + H],
                                     volume=[150.0, 0.0, 60.0, 60.0], bid_close=0.1, ask_close=0.12))
    c = feed._candles_cv()
    q = c[c.time <= T0].groupby("ticker").last()
    assert list(q[q.cumvol > BT.MIN_VOLUME].index) == ["A"]
    q = c[c.time <= T0 + H].groupby("ticker").last()
    assert sorted(q[q.cumvol > BT.MIN_VOLUME].index) == ["A", "B"]


def test_run_round_ledger_reconciles_with_netting_and_guard():
    d, c = _panel()
    c = c.assign(price_low=0.05, price_high=0.20, bid_close=0.10, ask_close=0.12)
    c = pd.concat([c, c[c.time == T0 + H].assign(time=T0 + 2 * H)])
    d.loc[d.player_id == "A", "p"] = 0.6
    s = signals(d, candles=c)
    R, book = run_round(s, c, "blend", 1000.0)
    assert any(r[3] == "buy" for r in book.ledger)
    assert 1000.0 + sum(r[-1] for r in book.ledger) == pytest.approx(book.cash)
    R2, book2 = run_round(s, c, "blend", 1000.0, max_unmatched=0.03)     # U >= 0.1 every hour
    assert not any(r[3] == "buy" for r in book2.ledger) and R2 == 0

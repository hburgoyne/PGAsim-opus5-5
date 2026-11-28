"""Tidy tables from the cached raw Kalshi files.

  kalshi_series   one row per series: kind, fee type, fee multiplier
  kalshi_events   one row per event
  kalshi_markets  one row per market: player / matchup label, volume, result, open/close times
  kalshi_candles_<p>m  one row per (market, candle): yes bid/ask/trade OHLC, volume, OI
"""
from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd

from pgasim.http import RAW, REPO, read_cache
from pgasim.markets.kalshi import PGA_SERIES

OUT = REPO / "data" / "processed"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def build_meta() -> dict[str, pd.DataFrame]:
    srows, erows, mrows = [], [], []
    for s, kind in PGA_SERIES.items():
        ser = read_cache(RAW / "kalshi" / "series" / f"{s}.json.gz") or {}
        srows.append(dict(series=s, kind=kind, title=ser.get("title"), fee_type=ser.get("fee_type"),
                          fee_multiplier=ser.get("fee_multiplier")))
        for e in read_cache(RAW / "kalshi" / "events" / f"{s}.json.gz") or []:
            erows.append(dict(series=s, kind=kind, event_ticker=e["event_ticker"],
                              title=e.get("title"), sub_title=e.get("sub_title"),
                              competition=(e.get("product_metadata") or {}).get("competition"),
                              mutually_exclusive=e.get("mutually_exclusive")))
            ms = read_cache(RAW / "kalshi" / "markets" / s / f"{e['event_ticker']}.json.gz") or []
            for m in ms:
                mrows.append(dict(
                    series=s, kind=kind, event_ticker=e["event_ticker"], ticker=m["ticker"],
                    title=m.get("title"), yes_sub_title=m.get("yes_sub_title"),
                    status=m.get("status"), result=m.get("result"),
                    open_time=m.get("open_time"), close_time=m.get("close_time"),
                    settlement_ts=m.get("settlement_ts"),
                    volume=_f(m.get("volume_fp")), open_interest=_f(m.get("open_interest_fp")),
                    last_price=_f(m.get("last_price_dollars")),
                    price_structure=m.get("price_level_structure"),
                    strike_type=m.get("strike_type"), floor_strike=m.get("floor_strike"),
                    cap_strike=m.get("cap_strike"),
                ))
    ev = pd.DataFrame(erows)
    mk = pd.DataFrame(mrows)
    # a top-10 book listed under a winner series (KXTHEOPEN-TOP1025)
    top = ev.event_ticker.str.contains(r"-TOP10", regex=True) & ev.kind.eq("winner")
    ev.loc[top, "kind"] = "top10"
    mk.loc[mk.event_ticker.isin(ev.event_ticker[top]), "kind"] = "top10"
    # Kalshi sometimes lists a player twice in one event (e.g. KXPGATOUR-PGC26: -AAR with 0 volume
    # and -ARAI that traded and settled); keep the most traded listing so name matching stays unique
    # (only one-market-per-player books; matchup events legitimately repeat names)
    per_player = mk.kind.isin(["winner", "top5", "top10", "top20", "top40", "make_cut",
                               "r1_lead", "r2_lead", "r3_lead"]) & mk.yes_sub_title.notna()
    v = mk.volume.fillna(0)
    keep = v.groupby([mk.event_ticker, mk.yes_sub_title]).transform("max")
    dup = per_player & mk.duplicated(["event_ticker", "yes_sub_title"], keep=False)
    first_max = mk[dup & (v == keep)].drop_duplicates(["event_ticker", "yes_sub_title"]).index
    mk = mk[~dup | mk.index.isin(first_max)]
    for c in ("open_time", "close_time", "settlement_ts"):
        mk[c] = pd.to_datetime(mk[c], utc=True, errors="coerce", format="ISO8601")
    first = mk.groupby("event_ticker").agg(first_open=("open_time", "min"),
                                          last_close=("close_time", "max"),
                                          n_markets=("ticker", "size"), volume=("volume", "sum"))
    ev = ev.merge(first, left_on="event_ticker", right_index=True, how="left")
    return dict(kalshi_series=pd.DataFrame(srows), kalshi_events=ev, kalshi_markets=mk)


def build_candles(period: int = 60) -> pd.DataFrame:
    rows = []
    for f in glob.glob(str(RAW / "kalshi" / f"candles_{period}m" / "*" / "*" / "*.json.gz")):
        p = Path(f)
        ticker = p.name.split(".json")[0]
        series = p.parent.parent.name
        for c in read_cache(p) or []:
            # the live endpoint suffixes fields (close_dollars, volume_fp); /historical does not
            pr, b, a = c.get("price") or {}, c.get("yes_bid") or {}, c.get("yes_ask") or {}

            def g(d, k):
                return _f(d.get(k, d.get(f"{k}_dollars")))
            rows.append((series, ticker, c["end_period_ts"], g(b, "open"), g(b, "close"),
                         g(b, "high"), g(a, "open"), g(a, "close"), g(a, "low"),
                         g(pr, "close"), g(pr, "mean"), g(pr, "previous"),
                         _f(c.get("volume", c.get("volume_fp"))),
                         _f(c.get("open_interest", c.get("open_interest_fp")))))
    df = pd.DataFrame(rows, columns=["series", "ticker", "ts", "bid_open", "bid_close", "bid_high",
                                     "ask_open", "ask_close", "ask_low", "price_close",
                                     "price_mean", "price_previous", "volume", "open_interest"])
    df["time"] = pd.to_datetime(df["ts"], unit="s", utc=True)
    df["event_ticker"] = df["ticker"].str.rsplit("-", n=1).str[0]
    return df


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, df in build_meta().items():
        df.to_parquet(OUT / f"{name}.parquet", index=False)
        print(f"{name}: {len(df):,} rows")
    c = build_candles(60)
    c.to_parquet(OUT / "kalshi_candles_60m.parquet", index=False)
    print(f"kalshi_candles_60m: {len(c):,} rows")


if __name__ == "__main__":
    main()

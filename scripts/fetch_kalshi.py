"""Fetch Kalshi metadata (series, events, markets) and candles for every PGA Tour series.

One process only: all requests share one throttle (Kalshi answers 429 to bursts from several
processes even when the average rate is low). Requests run on a small thread pool.

usage: python -m scripts.fetch_kalshi meta [kind,...]
       python -m scripts.fetch_kalshi candles 60 winner,top10 ...
"""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from pgasim.markets.kalshi import PGA_SERIES, Kalshi

WORKERS = 6
# thin non-winner markets add little to the audit and cost one request each
MIN_VOLUME = {"winner": 0.0}
DEFAULT_MIN_VOLUME = 100.0


def ts(s: str | None) -> int | None:
    if not s:
        return None
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def meta(k: Kalshi, kinds: set[str] | None) -> None:
    with ThreadPoolExecutor(WORKERS) as pool:
        for s, kind in PGA_SERIES.items():
            if kinds and kind not in kinds:
                continue
            try:
                k.series(s)
                evs = k.events(s)
            except Exception as exc:
                print(f"  {s}: {exc}", flush=True)
                continue
            def safe(e):
                try:
                    return k.markets(e["event_ticker"])
                except Exception as exc:  # a rerun picks up whatever failed
                    print(f"  {e['event_ticker']}: {exc}", flush=True)
                    return []
            n = sum(len(x) for x in pool.map(safe, evs))
            print(f"{s:20s} events={len(evs):5d} markets={n:6d}", flush=True)


def candles(k: Kalshi, period: int, kinds: set[str]) -> None:
    now = int(datetime.now(timezone.utc).timestamp())
    # markets settled before this are served by /historical/*, later ones by the live endpoints
    cutoff = ts((k.c.get("historical/cutoff") or {}).get("market_settled_ts")) or 0

    def one(s, m):
        a = ts(m.get("open_time"))
        b = min(now, ts(m.get("close_time")) or now)
        if not a or b <= a:
            return
        try:
            k.candles(s, m["ticker"], a, b, period=period,
                      historical=(ts(m.get("settlement_ts")) or now) < cutoff)
        except Exception as exc:  # a rerun picks up whatever failed
            print(f"  {m['ticker']}: {exc}", flush=True)

    # group events of all requested series by tournament code (newest first), so that every
    # market type of one tournament is fetched together
    jobs: dict[str, list] = {}
    for s, kind in PGA_SERIES.items():
        if kind not in kinds:
            continue
        for e in k.events(s):
            code = e["event_ticker"].split("-")[1] if "-" in e["event_ticker"] else e["event_ticker"]
            jobs.setdefault(code, []).append((s, kind, e))
    with ThreadPoolExecutor(WORKERS) as pool:
        # tournament-level markets first (codes end in the year), newest first; matchups last
        for code in sorted(jobs, key=lambda cde: (not cde[-2:].isdigit(), -int(cde[-2:]) if cde[-2:].isdigit() else 0)):
            n = 0
            for s, kind, e in jobs[code]:
                lo = MIN_VOLUME.get(kind, DEFAULT_MIN_VOLUME)
                ms = [m for m in k.markets(e["event_ticker"])
                      if float(m.get("volume_fp") or 0) > max(lo, 0.0)]
                list(pool.map(lambda m, s=s: one(s, m), ms))
                n += len(ms)
            print(f"{code}: {len(jobs[code])} events, {n} traded markets", flush=True)


if __name__ == "__main__":
    k = Kalshi(per_second=6)
    if sys.argv[1] == "meta":
        meta(k, set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None)
    else:
        candles(k, int(sys.argv[2]), set(sys.argv[3].split(",")))

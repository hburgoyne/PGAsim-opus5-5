"""Season replay: every event of a season through the live engine on ONE paper account.

usage: python -m scripts.build_season [season] [--events id,id,...] [--no-fixed] [--out PATH]

Exploratory, not a test (docs/PREREGISTRATION.md, test-half usage log): the registered results
are the backtests' per-round G. This replay answers a different question: what one bankroll
would have done trading every round-leader market of the season with the live engine.

* One Account (pgasim.live.engine.Account) starts at $1,000. Every event's HistoricalFeed frames
  are merged into one time-ordered schedule, so events played in the same week (opposite-field
  events) trade concurrently on the same money. Round books are sized off the account bankroll
  as it stands, and MAX_DEPLOYED (50 %) caps the cost of all unsettled round books of all events
  plus pending buy orders. A round book settles when Kalshi settled the round, at Kalshi's
  settlement values; P&L is credited to the account then.
* Side by side, the registered style: every round book traded on its own fixed $1,000 with its
  own 50 % cap, rounds and events independent, as `run_round` in the H2 backtests (G = mean
  ln(1 + R) per round).
* Summaries (pgasim.markets.report.season_summary): multiple from summed ln(1 + R), fit
  (events starting before 2026-07-01) and test halves, without the best 1 / 3 / 10 rounds, top-10
  share of log growth, G with a bootstrap CI over events, YES / NO P&L.

Writes data/playback/season.json (or --out): per-book rows (event, book, half, start, settle_t,
pnl, R_acc, R_book, yes_pnl, no_pnl), the bank path, both summaries, the registered verdict line
(read from the summary table of docs/PREREGISTRATION.md), git commit and library versions.
Winner shadow books are not part of the account (they are shown per event by build_playback).
A full 2026 season takes roughly as long as build_playback twice (one pass per mode).
"""
from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import scipy

from pgasim.data.snapshots import tagged
from pgasim.http import REPO
from pgasim.live.engine import Account, Engine, _buys
from pgasim.live.feed import HistoricalFeed
from pgasim.markets.backtest import MAX_DEPLOYED, fee_pc
from pgasim.markets.report import season_summary

P = REPO / "data" / "processed"
OUT = tagged(REPO / "data" / "playback") / "season.json"
SPLIT = pd.Timestamp("2026-07-01", tz="UTC")
START = 1000.0
N_SIMS = 1000
LABEL = "Exploratory replay, not a test"


class FixedEngine(Engine):
    """Registered style, as `run_round` in the backtests: every round book is independent, with
    its own fixed $1,000 (no compounding) and its own MAX_DEPLOYED cap, even while the previous
    round's book is unsettled (the default engine caps all open round books of an event together)."""

    def _room(self, key, bank, book):
        if key == "W":
            return super()._room(key, bank, book)
        pend = sum(o.n * (o.price + fee_pc(o.price)) for o in self.s.orders
                   if o.book == key and o.action == "buy")
        return MAX_DEPLOYED * START - book.cost - pend

    def _check_exposure(self):
        for k, b in self.s.books.items():
            if k in self.s.settled:
                continue
            cap = MAX_DEPLOYED * (b.bankroll if k == "W" else START)
            assert b.cost <= cap + 0.01 * _buys(b) + 1e-6, f"book {k} exposure {b.cost:.2f} > {cap:.2f}"

    def _settle(self, key, payouts, source="espn"):
        super()._settle(key, payouts, source)
        if key != "W":
            self.s.bankroll = START


def _git() -> str:
    try:
        c = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "pgasim", "scripts"], cwd=REPO,
                               capture_output=True, text=True).stdout.strip()
        return c + ("+dirty" if dirty else "")
    except OSError:
        return "unknown"


def registered_verdicts() -> list[dict]:
    """H2-family rows of the summary table in docs/PREREGISTRATION.md (id, data, result)."""
    out = []
    for line in (REPO / "docs" / "PREREGISTRATION.md").read_text().splitlines():
        m = re.match(r"\|\s*(H2[a-z]?)\s*\|([^|]*)\|([^|]*)\|([^|]*)\|", line)
        if m:
            out.append(dict(id=m.group(1), test=m.group(2).strip(), data=m.group(3).strip(),
                            result=m.group(4).strip().replace("**", "")))
    return out


def _feeds(season: int, only: list[str] | None):
    ev = pd.read_parquet(P / "events.parquet")
    kmk = pd.read_parquet(P / "kalshi_markets.parquet")
    codes = set(kmk[kmk.kind.isin(["r1_lead", "r2_lead", "r3_lead"])].event_ticker.str.split("-").str[1])
    rat = pd.read_parquet(P / "ratings_rounds.parquet").drop_duplicates(["event_id", "player_id"])
    todo = ev[(ev.season == season) & (ev.scoring == "Medal")].sort_values("start")
    if only:
        todo = todo[todo.event_id.isin(only)]
    out = []
    for _, e in todo.iterrows():
        try:
            feed = HistoricalFeed(e.event_id)
        except Exception as exc:          # same tolerance as build_playback
            print(e.event_id, e["name"], "skipped:", exc, flush=True)
            continue
        if feed.code not in codes:
            continue
        half = "fit" if pd.Timestamp(e.start) < SPLIT else "test"
        out.append((e, feed, rat[rat.event_id == e.event_id].set_index("player_id"), half))
    return out


def _row(e, half, key, st, settle_order):
    return dict(event=e.event_id, name=e["name"], book=key, half=half, start=str(pd.Timestamp(e.start).date()),
                settle_t=st["t"], source=st.get("source"), pnl=st["pnl_exact"], R_acc=st.get("R_acc"),
                R_book=st["R"], R=st["R"], book_start=st["start"], bank_after=st["bankroll_after"],
                yes_pnl=st["yes_pnl"], no_pnl=st["no_pnl"], fills=st["fills"], order=settle_order)


def run_account(feeds) -> dict:
    acc = Account(START)
    engines = [Engine(feed, rat, n_sims=N_SIMS, account=acc) for _, feed, rat, _ in feeds]
    sched = sorted((t, i) for i, (_, feed, _, _) in enumerate(feeds) for t in feed.times())
    rows, seen, peak, peak_t = [], set(), 0.0, None
    t0 = time.time()
    for k, (t, i) in enumerate(sched):
        e, feed, _, half = feeds[i]
        eng = engines[i]
        eng.step(feed.frame(t))
        for key, st in eng.s.settled.items():
            if key != "W" and (i, key) not in seen:
                seen.add((i, key))
                rows.append(_row(e, half, key, st, len(rows)))
        ratio = acc.open_cost(pending=False) / acc.bank if acc.bank > 0 else 0.0
        if ratio > peak:
            peak, peak_t = ratio, str(t)
        if k % 200 == 0:
            print(f"  account pass {k}/{len(sched)} {t} bank {acc.bank:,.2f} ({time.time()-t0:.0f}s)", flush=True)
    unsettled = [dict(event=feeds[i][0].event_id, book=k) for i, eng in enumerate(engines)
                 for k in eng.s.books if k != "W" and k not in eng.s.settled]
    # I8 check: a later round's book filled before the previous round's book settled
    overlaps = 0
    for eng in engines:
        for r in (1, 2):
            a, b = eng.s.settled.get(f"R{r}"), eng.s.books.get(f"R{r+1}")
            if a and b and a["t"]:
                fills = [x[0] for x in b.ledger if x[3] == "buy"]
                overlaps += bool(fills) and min(fills) < pd.Timestamp(a["t"])
    return dict(rows=rows, bank_final=acc.bank, peak_open_share=peak, peak_t=peak_t,
                unsettled=unsettled, overlaps=int(overlaps))


def run_fixed(feeds) -> list[dict]:
    rows = []
    for e, feed, rat, half in feeds:
        eng = FixedEngine(feed, rat, n_sims=N_SIMS, bankroll=START)
        for t in feed.times():
            eng.step(feed.frame(t))
        for key, st in eng.s.settled.items():
            if key != "W":
                rows.append(_row(e, half, key, st, len(rows)))
        print(f"  fixed pass {e['name']}: " + ", ".join(f"{k} {v['R']:+.3f}" for k, v in eng.s.settled.items()
                                                       if k != "W"), flush=True)
    return rows


def main(season: int, only: list[str] | None, fixed: bool, out) -> None:
    feeds = _feeds(season, only)
    print(f"{len(feeds)} events with round-leader markets", flush=True)
    acc = run_account(feeds)
    rows = acc.pop("rows")
    bank = [[None, START]] + [[r["settle_t"], r["bank_after"]] for r in sorted(rows, key=lambda x: x["order"])]
    fx = run_fixed(feeds) if fixed else []
    data = dict(
        label=LABEL, season=season, split=str(SPLIT.date()), start_bank=START, max_deployed=MAX_DEPLOYED,
        events=[dict(id=e.event_id, name=e["name"], start=str(pd.Timestamp(e.start).date()), half=half,
                     code=feed.code) for e, feed, _, half in feeds],
        account=dict(rows=rows, bank=bank, summary=season_summary(rows, "R_acc"), **acc),
        fixed=dict(rows=fx, summary=season_summary(fx, "R") if fx else None, bankroll=START),
        verdict=registered_verdicts(),
        build=dict(commit=_git(), numpy=np.__version__, scipy=scipy.__version__, pandas=pd.__version__,
                   python=platform.python_version(), n_sims=N_SIMS, events_filter=only,
                   generated=pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), default=str))
    s = data["account"]["summary"]
    _x = lambda v: "-" if v is None else f"{v:.2f}x"
    print(f"wrote {out}")
    if rows:
        print(f"account: {s['rounds']} rounds, {START:,.0f} -> {acc['bank_final']:,.2f} ({s['multiple']:.2f}x; "
              f"fit {_x(s['fit_multiple'])}, test {_x(s['test_multiple'])}; drop best 1/3/10 "
              + "/".join("-" if s["drop_best"][k] is None else f"{s['drop_best'][k]:.2f}" for k in ("1", "3", "10"))
              + f"x; "
              f"G {s['G']*100:+.2f}% CI {s['G_ci'][0]*100:+.2f}..{s['G_ci'][1]*100:+.2f}); peak open "
              f"{acc['peak_open_share']:.1%} of bank; overlaps {acc['overlaps']}; unsettled {len(acc['unsettled'])}")
    if fx:
        f = data["fixed"]["summary"]
        print(f"fixed $1k per round: {f['rounds']} rounds, G {f['G']*100:+.2f}% CI {f['G_ci'][0]*100:+.2f}.."
              f"{f['G_ci'][1]*100:+.2f}; fit G {f['fit_G'] or 0:+.4f}, test G {f['test_G'] or 0:+.4f}")


if __name__ == "__main__":
    a = sys.argv[1:]
    only = out = None
    if "--events" in a:
        i = a.index("--events")
        only = a[i + 1].split(",")
        del a[i:i + 2]
    if "--out" in a:
        i = a.index("--out")
        out = a[i + 1]
        del a[i:i + 2]
    fixed = "--no-fixed" not in a
    a = [x for x in a if x != "--no-fixed"]
    from pathlib import Path
    main(int(a[0]) if a else 2026, only, fixed, Path(out) if out else OUT)

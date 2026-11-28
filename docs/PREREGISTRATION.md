# Pre-registered tests

Each entry is written down **before** the test data is looked at. Results are appended below the
entry and the entry itself is never edited afterwards (git history is the record).

## H1: Top-N books are under-priced before round 1 (registered 2026-11-28)

**Discovery** (phase-0 audit, 10 tournaments whose top-N candles were fetched first:
AUCPBCS26, BAC26, BAOUC26, BICA26, BMC26, BUBC26, THRC26, TOC26, VIMO26, WOWTC26). Kalshi top-N
markets pay every tied player in full, so a fair top-5 book pays ~6.0 contracts, top-10 ~11.6.
Before R1 the books' mids summed to ~4.4 (top 5) and ~9.9 (top 10). Buying one contract of every
market at the ask 1 h before R1 returned +1.13 (top 5) and +0.93 (top 10) contracts per book
before fees; top 20 and later snapshots were negative.

**Rule (fixed now):**
* Snapshot: 1 h before the first round-1 tee time (ESPN), using the last hourly candle at or
  before it.
* For each of `KXPGATOP5` and `KXPGATOP10` separately: buy 1 contract of every market of the
  event whose yes ask at the snapshot is below $1 (no other filter). Hold to settlement.
* P&L per book = contracts that settle yes - sum of asks - fees, with Kalshi's quadratic taker
  fee 0.07 x C x P x (1 - P) rounded up to the cent per order, computed for orders of C = 100
  contracts and reported per contract.
* Unit: one event (tournament). Report the mean per event, a bootstrap 95 % CI over events, and
  each season separately.

**Test set:** every 2026 tournament with top-N candles **not** in the discovery list.

**Pass:** mean net P&L per book > 0 with the bootstrap CI excluding 0, for top 5 or top 10, and
not driven by one event (profit still > 0 after removing the best event).

**Known limits:** hourly-close asks may not have been fillable in size (no order-book history);
this is a test of mispricing, not yet of capacity. Capacity and live fills are checked from live
order-book recordings before any money is used.

### H1 result (2026-11-28): **FAILED**

`python -m scripts.test_h1_topn`, test set = 33 tournaments of 2026 not in the discovery list:

| Book | Set | Events | Mean cost | Mean payout | Fees | Net per book | 95 % CI | Return |
|---|---|---|---|---|---|---|---|---|
| Top 5 | discovery | 10 | 5.17 | 6.30 | 0.31 | +0.82 | +0.08 .. +1.68 | +15.8 % |
| Top 5 | **test** | 33 | 8.18 | 5.79 | 0.39 | **-2.78** | -6.11 .. -0.73 | -33.9 % |
| Top 10 | discovery | 10 | 10.72 | 11.50 | 0.59 | +0.19 | -0.82 .. +1.13 | +1.7 % |
| Top 10 | **test** | 33 | 14.13 | 11.18 | 0.66 | **-3.62** | -7.10 .. -1.19 | -25.6 % |

## H1b: forward test of H1 on events not yet played (registered 2026-11-28)

Descriptive only, not a finding: the top-5 book's cost fell through 2026 and was below its payout
from July on. Low prior. Same rule as H1, applied to every PGA Tour event that starts after
2026-11-28, using prices recorded live (order book, not hourly candles) so fills can be checked.
Evaluated once 20 events have been recorded; same pass criteria as H1.

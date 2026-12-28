# MT5 market-data audit, 28 December 2026

## Observed environment

Windows, system CPython 3.13.15 (no active virtual environment), MetaTrader5
5.0.6090. Terminal at C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe.
The first initialization failed. A subsequent read-only initialization
connected without supplied credentials. Separate EURUSD probes returned two
historical rows each at M1, M5, M15, M30, H1, H4, D1, W1 and MN1. Production
uses only D1. No inference about unsupported or untested timeframes.

## Acquisition and readiness

The first long pass returned four histories ending December 8 before
metadata requests failed. Retrying with the overlap work separated from
acquisition returned 28 exact canonical names and 28 D1 histories. Every
contract matched the research lot specification. All instruments had
at least 2096 cached observations. The private cache contained 59048
accepted completed observations. No source bars are distributed here.

The final audit returned nonzero because readiness was incomplete.

| Status | Symbols |
| --- | --- |
| READY | CADCHF, EURGBP, EURUSD, GBPCHF, GBPUSD, NZDCHF, USDCHF, XAUUSD |
| REVISED_BAR | GBPAUD, USDJPY, XAGUSD |
| INVALID_QUOTE | AUDCAD, AUDCHF, AUDUSD, EURCHF, NZDUSD, USDCAD |
| MISSING_FX | AUDJPY, AUDNZD, CADJPY, CHFJPY, EURAUD, EURJPY, EURNZD, GBPJPY, GBPNZD, NZDJPY, NZDCAD |

The three revised observations changed high and close for December 9.
Their existing histories remain quarantined, ending December 9. Other
accepted histories reached December 27. All 28 supplied enough indicator
samples. Only 25 passed the revision gate and eight passed every check.
Weekday gap counts include possible holidays. Missing FX means no validated
conversion observation at inspection time, even when a symbol exists.

A separate follow-up probe found 18 future-dated ticks with observed
offsets of approximately 114 to 2176 ms. No crossed or nonpositive quotes
were observed in that subset. The probe was taken at a different instant
and cannot attribute every prior rejection. Review host time synchronization
and broker clock quality. No clock setting or tolerance was changed.

## Overlap

The cached and frozen histories aligned on 58670 instrument dates with zero
one-sided dates within each common interval. OHLC differences were at most
3.56e-15 in price units. Spread differences were material on some dates,
up to 0.145 on gold. The comparison uses the broker spread directly and
causally imputed local spreads. Magnitudes are in instrument price units.

There were 106 different eligible crossings when the full local history
preceded the shorter broker window. Starting local indicators at the same
date removed all 106 differences. This isolates warm-up context on the
observed overlap. It does not validate the later revisions or imply that
the two sources will continue to agree. See historical_overlap_summary.csv.

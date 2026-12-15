# Bug fix report v2 - entry-sequence audit (2026-12-15)

Verified independently before fixing; regression tests in `scripts/test_research.py`
(all 37 tests pass across both suites).

## Confirmed and fixed

1. **Short reversal used the entry spread for its exit.**
   `regime_alpha.event_return` charged the spread at the entry bar for both
   directions. A short enters at the bid and covers at the ask, so its cost belongs
   at the exit bar. Fixed; event records now also carry signal, entry and exit dates.
   The corrected means reproduce the original numbers within rounding
   (V1 strong+high +0.363 %, V2 +0.310 % vs +0.310 % original).

2. **Completed-trade returns excluded the exit cost.**
   `mr_alpha.strategy_returns` appended a trade's return *before* the bar that paid
   the closing cost. It now runs through the exact `Account` (cash/units, buys at
   ask, sells at bid), so trade returns include exit costs by construction.
   Tests: flat-price long round trip loses one spread at the ask
   (-0.01/1.01), short round trip exactly -0.01, and the compounded trade log
   reconciles with the equity path.

3. **Turnover and exposure were derived from returns, not positions.**
   Fixed in the metrics audit: turnover = mean |position change| x 252, exposure =
   share of bars with a position. Test asserts exposure on a constructed path.

4. **Sortino used the std of negative returns only.**
   Fixed to downside deviation against a zero target over all observations.

5. **Volatility-target weights used the same bar's return.** Shifted by one bar;
   test proves future returns cannot change earlier weights.

6. **Multiple testing used |IC| as p-values.** Replaced by Fisher-combined
   per-instrument HAC p-values, BH on those, and a synchronized calendar-time block
   bootstrap (125/250/500-bar sensitivity) for the CI. The earlier q <= 0.038 claim
   was invalid; valid q values are 0.015-0.24.

## Additional findings

- Data integrity across all 28 D1 files: 0 malformed OHLC bars, 0 duplicate
  timestamps, 1 non-positive price bar, 25 jumps > 10 % (12 of them XAGUSD - real
  silver crashes). Missing spreads: median 0.1 % of bars, worst GBPJPY 29 % and
  XAGUSD/XAUUSD 26 % in old history - all imputed from past-only medians.
- The independent non-overlap analysis was reproduced exactly; its V1 variant is a
  conditional statistic, not an executable strategy, which the earlier reporting
  had conflated with V2.

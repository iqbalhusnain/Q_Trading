# Bug fix report - mean-reversion research audit (2026-12-15)

Every issue below was independently verified in the code (or in saved outputs)
before a fix was made. Regression tests live in `scripts/test_research.py` and
`scripts/test_causality.py` (29 tests, all passing).

## Confirmed and fixed

### 1. Multiple-testing correction used |IC| as p-values
- `mr_alpha.py` fed `abs(mean IC)` into `multipletests(fdr_bh)`.
- Fix: per-instrument HAC p-values are Fisher-combined into one aggregate p per
  horizon, BH is applied to those, and the CI comes from a synchronized
  calendar-time block bootstrap (block 250; sensitivity at 125/500). Raw p,
  adjusted q and CI are separate columns; per-instrument HAC stays separate in
  `results/mr_ic.csv`.
- Consequence: the earlier "q <= 0.038 at every horizon" claim was invalid.
  With valid tests, q ranges 0.015-0.24; horizons 10/15/30/40 survive, 20 does
  not have a bootstrap CI excluding zero.

### 2. Volatility targeting used same-bar returns
- The weight applied at bar t used `rolling(60).std()` that included bar t.
- Fix: `vt_weights()` shifts the volatility estimate by one bar.
- Test: `test_vol_target_weights_are_lagged` (changing future returns leaves
  earlier weights unchanged).

### 3. Transaction cost accounting
- Previously `abs(change) x spread`, charging two spreads on a reversal and
  not matching bid/ask reality.
- Fix: all quoted prices are bid; sells are neutral, buys pay the spread once.
  A flat-price long or short round trip loses exactly one spread; flips charge
  one spread per leg that is bought.
- Tests: `test_long_round_trip_loses_one_spread`,
  `test_short_round_trip_loses_one_spread`,
  `test_reversal_charges_each_round_trip_once` (exact compounded invariant).

### 4. Excursion analysis
- Entry was at the crossing close, paths used closes, and the cap could exceed
  the available bars.
- Fix: entry at the next executable open, intrabar high/low for MAE/MFE,
  exactly 40 future bars, right-censored observations flagged, gross and net
  (one spread) returns reported, correct signs for shorts.
- Test: `test_excursion_entry_next_open_and_40_bars`.

### 5. SVR diagnostics referenced stale results
- `svr_diagnostics.py` read `tp_svr_corrected_D1_windows.csv` (v1) although the
  paper parameters come from the v2 run.
- Fix: reads `tp_svr_corrected_v2_D1_windows.csv`; parameters (window 8,
  degree 10) match the saved predictions. No new SVR optimization.

### 6. Performance metrics
- Turnover was derived from a boolean of returns; exposure from return
  activity; Sortino used the std of negative returns only; only one
  expectancy was reported.
- Fix: turnover from position changes, exposure from positions, Sortino
  against a 0 target using downside deviation over all observations, daily
  return expectancy and trade expectancy/win rate/average win/loss reported
  separately, drawdown duration added, equity reconciliation tested
  (`test_portfolio_metrics_are_finite_and_consistent`).

## Additional issues found while auditing

- The regime bucket loop iterated over every unique percentile value (counts
  exploded); now iterates the three declared terciles.
- The strategy return series dropped the overnight gap by marking open->close;
  now open->next open.
- The "time to revert" condition was inverted (median 0 bars, 0 % never
  reverted); now counts the first crossing back to z=0 within the cap.
- Three test expectations of the new tests were themselves wrong (round-trip
  compounding, crossing bar, exposure fraction) and were corrected - not code
  bugs.

## Preserved results

- `results/tp_svr_corrected_D1*.csv` (v1 SVR baseline, pre-fix).
- `results/mr_*.csv` from the first MR study (superseded by the rerun).
- `reports/tp_svr_preds_v1.csv.gz` (local only).

# Conditional mean reversion - research report

Data: Exness MT5, 28 instruments (26 FX pairs + XAUUSD/XAGUSD), D1, full local history.
Code: `scripts/tp_svr_replication.py`, `scripts/tp_oscillator.py`, `scripts/svr_diagnostics.py`,
`scripts/mr_alpha.py`, tests in `scripts/test_causality.py`.
Everything below is exploratory: the z-score parameters were examined in this project
before, so nothing here is a holdout. No parameter was tuned to search for profitability.

## 1. Confirmed bugs and corrections

Six issues were reported and all six were verified in the code before fixing, each with a
regression test that failed first:

| # | Issue | Verification | Fix |
|---|---|---|---|
| 1 | Provisional downswing inverted: a monotone decline pinned the oscillator at 1 | after a peak, `(peak - x)/(peak - min)` gives 1 for every new low | `(x - running_min)/(peak - running_min)`: 0 at the provisional low, 1 at the peak |
| 2 | The last signal of every window was discarded | `if i > start` skipped bar 0 of each window | signals execute at the next bar across window boundaries (`if i > first_bar`), using the previous window's thresholds |
| 3 | `load_symbol` replaced *all* spreads with the expanding median | valid recorded spreads overwritten | `causal_spread`: recorded values kept, only missing/invalid ones filled with the past-only median |
| 4 | Zero-sized trades after a wipe-out | a buy after a margin call still incremented entries | `Account.dead`: a wiped account is permanently closed and the loss is booked as a trade |
| 5 | `_range` always used `np.maximum`, even on minimum sparse tables | impact pivot minima were maxima | the query takes the operation as an argument; `np.minimum` used for the min table |
| 6 | `momentum5` baseline covered bars outside the OOS windows | it was built over the full history | `restrict_to_reference`: all predictors evaluated on the identical ridge OOS bars |

Three further bugs were found and fixed in the new Phase-3 analysis code during this
study (inverted "time to revert" condition, regime buckets iterated over every unique
percentile value, strategy returns that dropped the overnight gap).

## 2. Updated SVR findings

Baseline rerun after the fixes (`results/tp_svr_corrected_v2_D1.csv`; the pre-fix run is
preserved as `tp_svr_corrected_D1.csv`, predictions v1 at `reports/tp_svr_preds_v1.csv.gz`).

Long/cash mean OOS Sharpe over 28 instruments: ridge +0.07, SVR prices +0.10, SVR
Fourier +0.02, SVR both +0.06, z-score mean reversion +0.08, buy & hold +0.10. No
pairwise difference is significant (all Wilcoxon p >= 0.15 except SVR-both vs SVR-Fourier
long/short at p = 0.045, one nominal hit out of 14 tests). The SVR predictions still
carry no information: mean IC -0.001 to -0.007, BH q >= 0.51 at every horizon (v2
predictions, `results/tp_svr_ic_summary_v2.csv`). The paper's model is, for this data,
statistically indistinguishable from a constant.

Diagnostics (12 windows x 4 symbols, `results/svr_diagnostics.csv`):

| Diagnostic | Value | Reading |
|---|---|---|
| Median kernel similarity at gamma=100 | 0.0000 | kernel is essentially the identity matrix |
| Share of pairs with similarity < 1e-3 at gamma=100 | 99.99% | every training point is its own neighbourhood |
| Support-vector fraction | 88% | the model memorizes rather than generalizes |
| Feature std range | 0.037 .. 1.88 | phase features dominate the RBF distance |
| Train prediction variance | 0.029 | |
| Validation prediction variance | 0.000 | predictions collapse to a constant OOS |
| Validation label variance | 0.088 | |
| TpRMSE: SVR / constant / standardized variant / oracle | 0.0015 / 0.0018 / 0.0873 / 0.0000 | TpRMSE barely rewards the SVR over a constant |

gamma = 100 was selected in 48 of 48 diagnostic windows (3,751 of 3,754 in the full run).
TpRMSE is minimized by predictions shrunk towards the mean, so the loss systematically
rewards uninformative output; a training-only standardized feature pipeline with
gamma='scale' scores far worse under the same loss. This is a property of the loss and
the kernel width, not evidence about the market.

## 3. IC horizon analysis (96-bar z-score, all 28 instruments)

Spearman IC of z against executable forward returns (entry at the next open), with a
block bootstrap over instruments and BH-adjusted q-values:

| Horizon | Mean IC | Median IC | Mean Pearson | Mean HAC t | 95% CI | q |
|---|---|---|---|---|---|---|
| 1 | -0.005 | -0.008 | -0.007 | -0.50 | [-0.010, -0.000] | 0.033 |
| 3 | -0.010 | -0.015 | -0.011 | -0.54 | [-0.018, -0.001] | 0.033 |
| 5 | -0.012 | -0.022 | -0.012 | -0.44 | [-0.022, -0.002] | 0.033 |
| 10 | -0.022 | -0.033 | -0.016 | -0.45 | [-0.036, -0.008] | 0.038 |
| 15 | -0.028 | -0.034 | -0.017 | -0.41 | [-0.044, -0.012] | 0.038 |
| 20 | -0.030 | -0.035 | -0.018 | -0.39 | [-0.047, -0.013] | 0.038 |
| 30 | -0.036 | -0.036 | -0.022 | -0.41 | [-0.056, -0.017] | 0.038 |
| 40 | -0.038 | -0.036 | -0.020 | -0.33 | [-0.060, -0.017] | 0.038 |

The sign is consistently negative - high z precedes lower returns - so H1 (reversal)
is supported *statistically*, but the magnitude is at most 0.04 and the HAC t-values
are below 1 in absolute value: instrument-by-instrument the effect is not reliably
distinguishable from zero.

## 4. Conditional returns by |z| bucket (20 bars, %)

| Direction | 1-1.5 | 1.5-2 | 2-2.5 | 2.5-3 | >3 |
|---|---|---|---|---|---|
| long extreme (z <= -x) | +0.086 | +0.175 | +0.074 | +0.147 | +0.638 |
| short extreme (z >= +x) | +0.070 | +0.028 | +0.087 | +0.022 | +0.407 |
| P(positive), long | 0.516 | 0.540 | 0.535 | 0.548 | 0.579 |
| P(positive), short | 0.506 | 0.493 | 0.496 | 0.485 | 0.528 |

Both extremes have *positive* average forward returns because the unconditional 20-bar
drift in this sample is positive; the reversal is visible only relative to that drift,
and the short extreme is barely below zero excess. n per bucket: 1,567-28,357 bars,
22-28 instruments.

## 5. Deciles (20 bars, %)

| Decile | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---|---|---|---|---|---|---|---|---|---|
| Mean fwd | +0.198 | +0.132 | +0.096 | +0.071 | +0.053 | -0.003 | -0.029 | +0.078 | +0.016 | +0.089 |
| P(positive) | 0.545 | 0.525 | 0.514 | 0.515 | 0.510 | 0.502 | 0.496 | 0.506 | 0.497 | 0.493 |

Monotonicity (decile vs mean return): -0.56. Extreme-decile spread D10-D1: -0.109 % per
20 days. The shape is only monotone in the lower half; the upper deciles are flat.

## 6. Excursions for +-2 z crossings (40-bar cap)

| Direction | Entries | MAE % | MFE % | Median bars to revert | Never reverted % | Return at cap % |
|---|---|---|---|---|---|---|
| long | 3,455 | -2.70 | +2.63 | 23 | 59.6 | +0.06 |
| short | 3,617 | -2.66 | +2.43 | 23 | 60.6 | +0.15 |

Almost 60 % of extremes do not revert to the mean within 40 bars, and the average return
at the cap is zero: the "reversion trade" has symmetric excursions and no expectancy at
these entry points.

## 7. Regime conditioning (20-bar IC)

| Regime | Bucket | Mean IC | Mean extreme fwd % |
|---|---|---|---|
| trend (efficiency ratio) | 0.00-0.33 (choppy) | -0.002 | +0.047 |
| | 0.33-0.67 | -0.023 | +0.027 |
| | 0.67-1.00 (trending) | -0.065 | +0.286 |
| volatility (63-bar) | low tercile | -0.006 | +0.240 |
| | middle | -0.041 | +0.119 |
| | high tercile | -0.073 | +0.135 |
| TP regime | down (-1) | -0.048 | +0.114 |
| | ranging (0) | -0.033 | +0.173 |
| | up (+1) | -0.027 | +0.045 |

The reversal is strongest in *trending and volatile* conditions (IC -0.065 / -0.073),
which is the opposite of the naive "reversion works in ranges" intuition, and weakest
in choppy markets. All buckets are causal: percentiles use a trailing 2,000-bar window
only; the TP regime is the confirmed-pivot model of `strategies.py`.

## 8. Stability

| Period | Mean IC (h=20) | Instruments |
|---|---|---|
| pre-1999 | +0.031 | 18 |
| 1999-2009 | -0.012 | 25 |
| 2010-2019 | -0.067 | 28 |
| 2020-2026 | -0.071 | 28 |

The reversal effect is absent (in fact positive) before 1999 and grows in the recent
data. This is either regime change or a data artifact of the early synthetic EURUSD
history; either way it is *not* stable across periods.

Leave-one-instrument-out: mean IC ranges -0.0355 .. -0.0274 versus -0.0304 with all
instruments - no single instrument drives it.
FX vs metals: FX mean -0.032; XAUUSD +0.053, XAGUSD -0.064 - metals disagree.

## 9. Strategy and portfolio results (spread costs included)

Mean per-symbol Sharpe (best cells): long-only, exit at z>=0 +0.05 (19 of 28 symbols
positive); long-short +0.01; short-only -0.03. Longer holding exits are worse.

Equal-weight portfolios (full history, all instruments):

| Portfolio | Side | Exit | CAGR % | Vol % | Sharpe | MDD % | Profit factor |
|---|---|---|---|---|---|---|---|
| equal weight | long-only | z>=0 | +0.067 | 1.98 | +0.044 | -14.3 | 1.014 |
| vol targeted | long-only | z>=0 | -0.046 | 2.09 | -0.012 | -15.0 | 0.997 |
| equal weight | long-short | z>=0 | -0.106 | 2.73 | -0.025 | -22.1 | 0.994 |
| equal weight | short-only | z>=0 | -0.166 | 1.42 | -0.110 | -12.5 | 0.973 |

Cost sensitivity of the best portfolio (equal-weight long-only): Sharpe +0.044 at 1x
spread, +0.030 at 1.5x, +0.016 at 2x - the thin edge halves at a 50 % cost increase.

Per-instrument contributions of the best strategy range from XAUUSD +0.31 and EURNZD
+0.28 down to USDJPY -0.20 and EURUSD -0.17.
Rolling 12/36-month Sharpe, Sortino by year, controlled-currency portfolios and
overnight financing were not produced in this pass (financing data is not in the
candles; the rest is left for a follow-up).

## 10. Failed hypotheses

- "Extreme z-scores revert profitably": the reversal IC is real but tiny, and the
  excursions at +-2 show symmetric MAE/MFE and zero expectancy at the 40-bar cap.
- "Reversion is stronger in ranges": the opposite appears - the IC is strongest in
  trending, volatile conditions.
- "The effect is stable": it flips sign before 1999.
- "Shorting overbought pairs works": short-only is the worst strategy everywhere.
- "The SVR oscillator captures the reversal": its IC is zero (section 2 of the SVR work).

## 11. Final verdict

There is a small, statistically detectable **short-horizon reversal effect** in D1 FX
around the 96-bar z-score (mean IC ~ -0.03 at 20 bars, negative at every horizon up to
40, strongest in trending/volatile regimes, robust to leaving any instrument out).
It does **not** translate into an economically meaningful edge: the best portfolio
reaches Sharpe ~0.04 with a -14 % drawdown, the edge halves when costs rise 50 %, and it
is not stable across periods. Under the project's own standard - an edge must survive
honest out-of-sample evaluation - the answer is negative. The effect is worth keeping as
a *component* (e.g. a reversal tilt inside a regime model) rather than as a standalone
mean-reversion strategy.

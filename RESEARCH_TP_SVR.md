# SVR turning-point replication - corrected audit and predictive-power study

Paper: El-Yaniv & Faynburd, *Autoregressive short-term prediction of turning points
using support vector regression*, arXiv:1209.0127.
Code: `scripts/tp_svr_replication.py`, `scripts/tp_oscillator.py`,
`scripts/tp_svr_ic.py`, tests in `scripts/test_causality.py`.
Data: Exness MT5, 28 instruments, D1, continuous rolling windows
(504 train / 60 validation / 60 test, advance 60), raw quote-currency prices,
recorded spreads charged on every fill.

## 1. Audit findings (all verified before fixing)

| # | Finding | Verified how | Verdict |
|---|---|---|---|
| 1 | Simulator counted only completed trades; windows could show zero trades with nonzero P&L | 1,178 SVR windows with `trades=0` and `|ret|>0`; AUDJPY task 3854: `trades=0`, `ret=-40.86%` (an open position marked to market) | confirmed |
| 2 | Train and validation labels shared the test-start cutoff | one `labels_at(c, te.start)` for both segments | confirmed |
| 3 | Feature row t included `close[t]` while the target is Gamma(t) | `sliding_window_view` aligned so row t ends at t | confirmed |
| 4 | Independent evenly spaced tasks, equity not carried, spread imputed from the full series | code + saved CSVs | confirmed |
| 5 | 250-bar impact guard removed every validation label | impact labels in the 60 bars before a cutoff: 0 | confirmed |
| 6 | Long/short could not open a short from cash; `sell` from a long always opened a short even in long/cash | `action_for`/`Account` code path | confirmed |

Additional accounting bug found while re-checking the corrected run: margin-call wipe-outs
were not recorded as closed trades (`entries - exits != open positions`). Fixed and the
trading table re-simulated from the saved predictions.

## 2. Fixes

1. **Trade accounting**: `Account` tracks entries, exits, completed trades, the open
   position and realized P&L; unrealized P&L is the residual. Wipe-outs count as a lost
   trade. Invariants: `entries = exits + open`, `realized + unrealized = total`.
2. **Leakage**: training labels use cutoff = validation start, validation labels
   cutoff = test start. Regression test: perturbing validation prices leaves training
   labels unchanged.
3. **Feature alignment**: row t uses closes `t-window .. t-1` only (paper's W_t),
   with alignment tests (changing close[t] leaves row t unchanged; close[t-1] changes it).
4. **Walk-forward**: continuous non-overlapping 60-bar test windows, positions and
   equity carried across windows, idle periods counted as zero returns, identical dates
   for every model and buy & hold, spreads imputed by an expanding median of past spreads.
5. **Impact pivots**: no fixed guard. Each label is computed only from data before its own
   cutoff, so later revisions cannot contaminate it; the oscillator is extended through
   the open swing with a provisional pivot at the running extreme. All three pivot types
   now label all 60 validation bars of a typical window.
6. **Long/short symmetry**: shorts open from cash, long/cash never shorts, flips pay one
   spread on the new leg.
7. The paper's TpRMSE is unchanged. The argmin tie-break is unchanged (first minimum in
   row-major order) but ties are now counted and reported.

## 3. Protocol

- Continuous rolling windows, 504/60/60, step 60, per symbol; 28 instruments.
- SVR grid C {0.1, 1, 100} x gamma {100, 1, 1e-4} (= 1/sigma^2) x epsilon {0.01, 0.05, 0.1};
  thresholds on 0.01 grid, T_low < T_high, both selected by validation TpRMSE.
- Degree-10 pivots, 8-bar window, prices min-max normalized per window, Fourier
  amplitude/phase of the normalized window.
- Trading: all-in; long/cash (paper rule) and long/short; next-open fills; spread paid.
- Every model and buy & hold evaluated on the same bars (3,754 windows per model).

## 4. Trading results (corrected)

Long/cash:

| Model | Mean SR | Median SR | Mean return | Symbols positive |
|---|---|---|---|---|
| ridge | +0.03 | +0.05 | +1.3% | 54% |
| SVR prices | +0.01 | +0.00 | -0.8% | 43% |
| SVR Fourier | +0.04 | +0.01 | +6.7% | 46% |
| SVR prices + Fourier | +0.03 | -0.01 | +1.6% | 46% |
| mean-reversion z | +0.07 | +0.05 | +4.8% | 50% |
| buy & hold | +0.10 | +0.05 | +30.7% | 50% |

Long/short: every model is between -0.07 and +0.01 mean Sharpe with negative mean
returns; buy & hold stays +0.10 / +30.7%.

Paired Wilcoxon over symbols: no significant difference between SVR variants or against
ridge (all p >= 0.12); buy & hold beats everything but not significantly (p >= 0.056
except SVR-both long/short at p = 0.20).

## 5. Threshold degeneracy (Phase 2)

- SVR-both selects T_low = 0 in 67% of windows; 67% of windows have tied minima;
  96% of tied windows land on T_low = 0 (argmin picks the smallest T_low first).
- The median per-window SVR prediction has standard deviation 0.00 - the RBF-SVR output
  is nearly constant within a window.
- In SVR-both windows, 98% of predictions sit above T_high: only sell signals, hence
  almost no trades in long/cash.
- The TpRMSE optimum is not literally the never-trade corner, but it is flat: any
  constant prediction near the oscillator mean scores well, and ties resolve to the
  least active cell. This is a property of the loss, not of the data.

## 6. Predictive power (Phase 3, independent of the trading rules)

Mean Spearman IC against executable forward returns (entry at next open), with
block-bootstrap CI over the 28 instruments and BH-adjusted q-values:

| Predictor | IC range (h = 1..20) | q-value | Reading |
|---|---|---|---|
| SVR prices + Fourier | -0.001 .. +0.005 | 0.98 | no information |
| SVR Fourier | -0.001 .. +0.005 | 0.98 | no information |
| SVR prices | -0.003 .. -0.001 | 0.88 .. 0.98 | no information |
| ridge | -0.013 .. -0.004 | 0.02 .. 0.32 | negligible reversal |
| mean-reversion z | -0.035 .. -0.007 | 0.01 .. 0.03 | weak reversal |
| past 5-bar return | -0.016 .. -0.011 | < 0.03 | weak reversal |

- H1 (low predicted oscillator precedes positive returns): not supported for the SVR
  models - their IC is indistinguishable from zero at every horizon.
- H2 (the model predicts continuation instead of reversal): not supported either - no
  predictor has a positive IC.
- Deciles (h = 5): no monotone structure (|monotonicity| <= 0.22), extreme-decile
  spreads <= 0.06% per 5 days - economically nil.
- Turning points: SVR peak recall 0.63-0.65 with precision 0.29-0.33; trough recall
  0.02-0.17. Ridge peaks: recall 0.89, precision 0.42.

## 7. Old vs corrected results

| Model (long/cash) | Earlier mean task SR | Corrected mean SR |
|---|---|---|
| ridge | 0.27 | 0.03 |
| SVR prices | 0.37 | 0.01 |
| SVR Fourier | 0.35 | 0.04 |
| SVR prices + Fourier | 0.28 | 0.03 |
| buy & hold | 0.18 | 0.10 |

The earlier SVR results were inflated by the feature/label overlap (issue 3), empty
windows excluded from Sharpe averages (issue 1) and independent windows.

## 8. Research questions

1. **Does the model predict turning points better than simple baselines?** No. SVR
   precision/recall is comparable to or worse than ridge, and trough recall is near zero.
2. **Does the predicted oscillator contain information about future returns?** No for
   SVR (IC ~ 0, q ~ 0.98). Ridge carries a barely detectable negative IC (|IC| < 0.013).
3. **Do Fourier features add incremental predictive information?** No. Fourier-only,
   prices-only and combined SVR are statistically indistinguishable (all IC ~ 0,
   pairwise p > 0.12).
4. **Is there a statistically significant reversal or continuation effect?** In the
   *baselines*, yes: a small reversal effect (q < 0.03, |IC| <= 0.035) in the z-score and
   5-bar momentum predictors. In the TP models, neither.
5. **Why no profitability?** Primarily weak predictions: with IC ~ 0 there is nothing
   for the trading rule to convert. Secondarily the degenerate threshold selection
   (mostly inactive accounts). Costs matter little because trades are rare, and the
   sample is large (3,754 windows per model), so this is not a power problem.
6. **Worth pursuing?** The TP-SVR direction as tested: no. The only signal present in
   the data is weak short-horizon reversal, which the simple z-score baseline captures
   as well as anything here.

## 9. Limitations

- One broker, 28 FX/metals instruments, D1 only; the paper used the DJIA index.
- Degree-10 pivots only in the main run (momentum/impact implemented and tested but not
  swept); impact pivots need the documented 250-bar guard for a *provable* label bound,
  which is why the main experiment uses degree pivots.
- The paper's oscillator formula is ambiguous in the PDF; (x-T)/(P-T) is used, the only
  form consistent with its stated 0/1 boundary values.
- All-in sizing and one spread per fill; no slippage or financing.
- 60-bar test windows make per-window Sharpe noisy; the stitched per-symbol Sharpe and
  the IC analysis are the more reliable measures.

## 10. Reproduction

```powershell
python -m pytest scripts/test_causality.py -q
python scripts/tp_svr_replication.py --symbols EURUSD --max-windows 40
python scripts/tp_svr_replication.py --jobs 3 --save-preds
python scripts/tp_svr_replication.py --resim
python scripts/tp_svr_ic.py
```

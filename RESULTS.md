# Experiment log

Sections 1–10 use Exness MT5 data for 28 instruments (26 FX pairs + XAUUSD + XAGUSD).
The original report was generated on 2026-12-09. Section 11 uses a separate public sample.

> Every number here is in-sample unless stated otherwise. Parameter grids were searched
> after seeing results, so winners are optimistic estimates, not expected future returns.

## Data

| Timeframe | History | Bars per symbol |
|---|---|---|
| M15 | 2024-12 -> now | 47,248 .. 49,937 |
| H1 | 2007-08 -> now | 58,615 .. 100,768 |
| H4 | 1971 -> now | 16,563 .. 52,058 |
| D1 | 1971 -> now | 3,972 .. 15,837 |

All 28 symbols have all four timeframes. Downloaded with
`python scripts/update_data.py --timeframe <TF>`; raw CSVs stay out of git.
On 2026-12-09 D1/H4/H1 were deepened from the broker with
`update_data.py --since 1990-01-01` (most series now start 1990-1993). Tables in
sections 1-5 were computed on the shallower history that predated this pass and
are kept for the record - re-run them before trusting the exact numbers.

## Backtest conventions

- Prices converted to USD using the relevant USD pair (so P&L is comparable across
  instruments); one lot per instrument (100,000 units FX, 100 oz gold, 5,000 oz silver);
  10,000 starting equity.
- Spread taken from the data; zero spreads (missing in old broker history) are floored at
  the symbol's median spread.
- Signals are decided at a bar's close and executed at the next bar's open.

## 1. Mean reversion (all 28 assets)

Z-score of price vs its rolling mean: enter at +/- `entry`, exit inside `exit`.
Grid: window {48, 96, 192} x entry {1.0 .. 3.0} x exit {0.0, 0.5, 1.0} = 45 combos.
Value = mean Sharpe over 28 assets at the best grid point (blown accounts excluded).

| Timeframe | Best mean Sharpe | Best combo | Best single symbol |
|---|---|---|---|
| M15 | 0.54 | 192/3.0/0.0 | AUDJPY 1.36 |
| H1 | 0.47 | 192/2.0/1.0 | AUDCHF 1.33 |
| H4 | 0.49 | 48/1.0/1.0 | AUDCHF 1.24 |
| D1 | 0.54 | 96/1.5/0.0 | GBPNZD 1.52 |

Mean reversion is the only strategy family that stays positive on every timeframe.
It is also cost-sensitive: EURUSD M15 at default parameters returned +22.5 %
(Sharpe 0.41), but -22.8 % (Sharpe 0.07) with double the spread.

## 2. Momentum vs timeframe (all 28 assets)

MA crossover, grid fast {8, 16, 32} x slow {32, 64, 128}.

| Timeframe | Best mean Sharpe | Combo |
|---|---|---|
| M15 | +0.16 | 32/128 |
| H1 | -0.36 | 16/128 |
| H4 | +0.43 | 16/128 |
| D1 | +0.46 | 16/64 |

Momentum needs higher timeframes: at H1 it loses on average, from H4 it works.

## 3. Turning-point regime filter

Chan's later position: GARCH models volatility but not direction, and HMM regime
estimation is laggy and unstable in practice, so structural turning-point models are
preferred. Implemented in `strategies.py`:
- a swing high/low needs `k` bars on each side, so it is confirmed `k` bars later (causal);
- up regime = higher highs + higher lows, down regime = lower highs + lower lows;
- `momentum_regime` trades momentum only in the regime direction,
  `meanrev_regime` trades mean reversion only while the regime is neutral.

Matched comparison (same fast/slow pair, best `k` for the regime version; mean Sharpe
over 28 assets):

| Timeframe | Momentum | + regime | Regime wins |
|---|---|---|---|
| H1 | +0.16 | +0.25 | 8/9 pairs |
| H4 | +0.32 | +0.25 | 1/9 |
| D1 | +0.30 | +0.20 | 0/9 |

The regime filter helps exactly where momentum is otherwise broken (H1) and is
neutral-to-harmful on H4/D1 where plain momentum already works.

## 4. Multiple-testing check (Deflated Sharpe Ratio)

The best Sharpe of a grid is inflated by selection. The Deflated Sharpe Ratio
(Bailey & Lopez de Prado) gives the probability that the winner's true Sharpe is
above 0 after accounting for the number of trials, trial dispersion, skew and
kurtosis of returns, and sample length. Computed per symbol selection
(`scripts/deflated_sharpe.py`), every tried combination counted as a trial.

| Grid | Selections with DSR >= 0.95 | Median DSR |
|---|---|---|
| mean reversion D1 | 8 of 25 | 0.871 |
| momentum D1 | 3 of 22 | 0.820 |
| momentum H4 | 2 of 22 | 0.847 |
| momentum + regime H1 | 2 of 19 | 0.745 |

Most grid winners are not statistically significant once deflated; mean reversion
on D1 has the largest share of survivors.

## 5. Walk-forward validation

The decisive test (`scripts/walkforward.py`): anchored walk-forward with the first 50 %
of each symbol's history as training and 5 equal test windows. On every fold the best grid
combo is re-selected using only the past, then traded on the unseen window; all test
windows are stitched into one out-of-sample series. Position size 0.1 lot (at 1 lot most
symbols' entire grids die before the first fold). Train/test Sharpe are means over folds
of the selected combo; folds + and symbols + count positive test returns.

| Run | Folds | Train SR | Test SR | Folds + | Median OOS SR | Symbols + |
|---|---|---|---|---|---|---|
| meanrev D1 | 132 | +0.69 | +0.16 | 39% | +0.10 | 17/28 |
| meanrev D1 (rerun on deep data) | 130 | +0.20 | +0.05 | 48% | +0.00 | 12/28 |
| meanrev H4 | 130 | +0.73 | +0.06 | 46% | -0.01 | 10/28 |
| meanrev M15 | 130 | +0.62 | +0.07 | 45% | +0.00 | 13/28 |
| meanrev H1 | 130 | +0.71 | -0.10 | 42% | -0.01 | 11/28 |
| meanrev + regime D1 | 140 | +0.82 | +0.04 | 37% | -0.02 | 13/28 |
| momentum D1 | 130 | +0.33 | -0.20 | 35% | -0.24 | 10/28 |
| momentum H4 | 130 | +0.27 | -0.09 | 37% | -0.08 | 8/28 |
| momentum H1 | 130 | +0.04 | -0.20 | 33% | -0.46 | 7/28 |
| momentum M15 | 130 | -0.13 | -0.78 | 25% | -0.82 | 2/28 |
| regime D1 | 135 | +0.44 | -0.19 | 33% | -0.22 | 7/28 |
| regime H4 | 130 | +0.35 | -0.16 | 38% | -0.15 | 6/28 |
| regime H1 | 130 | +0.05 | -0.54 | 32% | -0.80 | 7/28 |
| regime M15 | 135 | -0.22 | -0.88 | 28% | -0.95 | 1/28 |

Conclusion: every family loses most of its edge out of sample - the classic
selection-optimism signature (train Sharpe well above test Sharpe). Only mean
reversion keeps a non-negative test Sharpe, best on D1, and even that is far
below its in-sample promise. On the deepened history the D1 rerun is essentially
flat (+0.05 fold mean, median +0.00, 12 of 28 symbols positive; XAUUSD/XAGUSD
produced no folds) - the survivor's edge shrinks further with more data.
Momentum and the regime variant fail walk-forward at every timeframe; the regime
gate does not rescue mean reversion either (D1: +0.04 fold mean, median -0.02,
13 of 28 symbols positive). Fold-level data: `results/wfo_*.csv`.

## 6. Complete grids

Full per-symbol grids (Sharpe for every parameter combination) are in `results/`:

- mean reversion: `grid_meanrev_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum: `grid_momentum_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum + regime: `grid_momentum_regime_H1.md`, `_H4.md`, `_D1.md`
- matching `sweep_*.csv` files with every metric (return, drawdown, trades, costs, blown flag)
- walk-forward fold data: `wfo_*.csv`
- pairs cointegration scan: `pairs_scan_D1.csv`

## 7. Data quality notes

- EURUSD M15 has 3 intraday holes (2025-01-03 1h; 2025-04-02 30m; 2025-04-17 30m). They are
  also missing at the broker, so they cannot be repaired.
- Old broker history contains zero spreads (e.g. XAUUSD H1 before ~2015); the backtester
  floors those at the symbol's median spread instead of assuming free trades.
- USDCAD, USDCHF and USDJPY are degenerate in the single-instrument backtests: the USD
  conversion marks one base unit at its USD value, which is identically 1.0 for USD-base
  pairs, so strategies trade floating-point noise and only pay spread costs. Their grid
  rows are meaningless; pairs trading avoids this by using raw quote-currency prices
  with USD-notional-normalized positions.

## 8. Engineering checks

- Buy-and-hold through the engine reproduces `close[-1] - open[0] - spread` exactly.
- No look-ahead: signals execute on the next bar's open; swing points are confirmed `k` bars late.
- The updater is idempotent: a second run leaves every CSV byte-identical.

## 9. Pairs trading (D1)

`scripts/pairs.py`: every combination of the 28 instruments (378 pairs) is screened
with Engle-Granger cointegration on log prices - regress log y on log x, ADF-test the
residual spread, estimate the half-life from an AR(1). Dropped: |corr| > 0.995
(mechanical spreads between two pairs sharing a currency), half-life > 250 bars,
fewer than 500 overlapping bars. The best pairs, each instrument used at most once,
are then traded with a rolling z-score of the spread (window 60, enter at |z| > 2,
exit inside 0.5), 10,000 USD notional per unit and 10,000 USD starting equity, paying
the relative spread of both legs. Prices are raw quote-currency prices: with P&L
normalized by USD notional the conversion cancels, and it sidesteps the degenerate
USD-base marking of the single-instrument engine (section 7).

129 pairs pass the filters. Backtests of the selected pairs:

| Pair | ADF p | Half-life | Sharpe | Return % | Max DD % | Trades | Costs $ |
|---|---|---|---|---|---|---|---|
| CADCHF/XAUUSD | 0.00 | 71 | 0.51 | +42.4 | -6.9 | 154 | 289 |
| USDCHF/XAGUSD | 0.00 | 50 | 0.31 | +26.0 | -15.5 | 128 | 278 |
| EURGBP/NZDCAD | 0.00 | 170 | 0.31 | +37.5 | -16.7 | 211 | 305 |
| EURAUD/GBPAUD | 0.00 | 107 | 0.21 | +18.9 | -21.6 | 172 | 646 |
| AUDUSD/USDCAD | 0.01 | 213 | 0.18 | +39.1 | -18.8 | 375 | 2,257 |
| NZDCHF/USDJPY | 0.01 | 154 | 0.14 | +24.0 | -29.8 | 198 | 568 |
| AUDCAD/EURUSD | 0.00 | 172 | 0.14 | +24.6 | -16.2 | 315 | 3,087 |
| CADJPY/GBPJPY | 0.00 | 143 | 0.11 | +11.2 | -14.0 | 223 | 858 |
| AUDCHF/CHFJPY | 0.00 | 183 | 0.03 | -24.9 | -70.7 | 323 | 3,236 |
| AUDNZD/GBPUSD | 0.02 | 235 | -0.17 | -47.6 | -56.6 | 328 | 3,252 |

9 of 10 positive, median Sharpe +0.16. Caveat: cointegration is measured on the same
history that is traded, so selection is in-sample and the table is optimistic.

Walk-forward version (`--walkforward`: anchored, first 50 % of history as training,
3 test folds, pairs and legs re-selected on the training window only):

| Fold | Test window | Pairs | Mean SR | Median SR | Positive |
|---|---|---|---|---|---|
| 1 | 1998-12 -> 2008-04 | 9 | +0.01 | +0.05 | 6/9 |
| 2 | 2008-04 -> 2017-08 | 9 | +0.05 | -0.06 | 3/9 |
| 3 | 2017-08 -> 2026-12 | 10 | -0.02 | -0.06 | 3/10 |

All folds: mean Sharpe +0.01, median -0.02, 12 of 28 pair-folds positive. The
in-sample pairs edge does not survive re-selection either - the same
selection-optimism signature as the single-instrument strategies (section 5).

## 10. TP-oscillator turning-point model

El-Yaniv & Faynburd (arXiv:1209.0127) predict a continuous "TP oscillator" instead of
direction: 0 at confirmed troughs, 1 at peaks, interpolated between. `strategies.py`
implements it on alternating pivots of degree k (`tp_oscillator`), plus a trading model
(`tp_oscillator_strategy`): features are normalized backward-window prices and Fourier
amplitude/phase coefficients; a ridge regression is refit every 128 bars on the history
that is fully determined at that time (a pivot is final only once the next opposite
pivot is confirmed, so labels never use the future) and predicts the oscillator bar by
bar; long while the prediction is below `entry` (near a trough), short above `exit`
(near a peak), holding in between.

Causality check: signals on EURUSD D1 are identical when the history is truncated after
6,000 bars. Single-run example: EURUSD D1 1971-2026 (window 8, k 10, 0.2/0.8) gives
Sharpe 0.29 with 81 trades and no blow-up.

Walk-forward (grid: window {8,16,32} x k {6,12,24} x entry {0.1,0.2,0.3} x
exit {0.7,0.8,0.9} = 81 combos, 5 folds, 50 % train):

| Run | Folds | Train SR | Test SR | Folds + | Median OOS SR | Symbols + |
|---|---|---|---|---|---|---|
| tp_oscillator D1 | 136 | +0.38 | -0.04 | 48% | +0.03 | 15/28 |
| tp_oscillator H4 | 131 | +0.36 | -0.11 | 44% | -0.04 | 12/28 |

Same verdict as every other family: the in-sample fit does not carry into re-selected
out-of-sample windows - consistent with the paper's own caveat that its Sharpe advantage
over buy-and-hold depends on how empty (no-trade) periods are counted. H4 is worse than
D1, so the paper's "lower timeframes are richer" hope is not confirmed here.

Exploratory marginals over folds (post-hoc - hypotheses, not conclusions): window 32
and k = 12 have the best test Sharpe on *both* timeframes (D1 median +0.26 / +0.16;
H4 +0.04 / +0.09), and entry 0.2 is the best entry on both. Exit thresholds disagree
between timeframes (D1 favors 0.7, H4 favors 0.9), so that knob is noise. The one
condition that is stable across two independent datasets is therefore: long backward
window (32), k = 12 pivots, entry 0.2 - favourable, but only modestly, and chosen after
seeing the results.

Validation on unseen data: that narrowed hypothesis (window 32, k 12, entry 0.2, exit
free over 0.7-0.9) was then run once on H1, a timeframe never used in the search:
mean OOS Sharpe -0.04, median +0.01, 13 of 28 symbols positive. The favourable region
does not carry over - it was selection noise from the marginals, not a stable edge.

## 11. Turning-point SVR

**Exploratory implementation check on public EURUSD D1 only.** The existing
section 10 ridge results do not measure the paper's SVR. The new runner
uses rolling out-of-sample blocks, a long/cash account and native quotes.
Its returns are not directly comparable to the fixed-unit long/short runs.

The [public EURUSD series](https://github.com/ejtraderLabs/historical-data/blob/fbd29b3cd85c0eea4f6e8b81c053f98fb3de22fd/EURUSD/EURUSDd1.csv)
has 2,400 daily rows from 2012-12-04 to 2022-03-04. For a separate test
checkout, rename Date to datetime and tick_volume to volume, round the
integer-like OHLC points to whole points and divide by 100,000. Treat
prices as bid and assume a constant spread of 10 points (one pip) since
the source has no spreads. Save as m15_data/EURUSD_D1.csv in that checkout.
Keep the original broker data separate.

Run `python scripts/run_tp_svr.py` and repeat with `--prices-only`.
Defaults are 8 past closes, degree 10 and 504/60/60 train/validation/test bars.
The first possible fill was 2015-02-09 and the last mark was 2022-03-04.
Results below use scikit-learn 1.8.0 and include all idle test days.

| Model | Cumulative return | Annualized daily Sharpe | Max drawdown | Fills | Time invested |
|---|---:|---:|---:|---:|---:|
| SVR with Fourier features | +3.82% | 0.19 | -8.03% | 12 | 13.73% |
| SVR with prices only | +7.73% | 0.38 | -5.46% | 14 | 11.44% |
| Buy and hold | -3.24% | -0.02 | -14.78% | 1 | 100% |

Both SVRs fitted 23 of 31 blocks. The other eight targeted cash because
there were too few pivots. The Fourier version completed six round trips
and the price-only version seven. The Fourier features did not improve
this sample. With so few trades and no measured costs beyond an assumed
spread, these results cannot establish a tradable edge.

## 12. SVR turning-point replication (El-Yaniv & Faynburd)

Full replication of arXiv:1209.0127 on our data:

- `scripts/tp_oscillator.py` - the paper's three pivot definitions (degree, momentum,
  impact), the Appendix A alternating-pivot extraction, and the TP oscillator.
- `scripts/tp_svr_replication.py` - features, RBF epsilon-SVR, exact TpRMSE, threshold selection,
  the rolling train/validation/test protocol, and the trading application.
- `scripts/test_causality.py` - 10 automated causality tests (`python -m pytest
  scripts/test_causality.py -q`), all passing.

### Audit of the earlier ridge implementation (section 10)

| Aspect | Earlier ridge version | Paper | Status |
|---|---|---|---|
| Pivot types | degree only | degree, momentum, impact | 2 of 3 missing |
| Alternation | keep more extreme on repeated type | Appendix A: discard phase then improve from the discarded set | simplified |
| Oscillator | (x-T)/(P-T), 0.5 outside pivots | Definition 4 | formula matches; outside-pivot fill deviates |
| Features | window / last price, DC skipped, raw amplitudes | min-max normalized prices + normalized Fourier amplitude/phase | normalization deviates |
| Regressor | ridge | epsilon-SVR, RBF | different |
| Hyper-parameters | none | C/sigma/epsilon grid + T_low/T_high by TpRMSE | missing |
| Loss | fixed 0.2/0.8 thresholds | exact TpRMSE | missing |
| Protocol | refit every 128 bars, 2000-bar cap | rolling 504/60/60 train/valid/test | different |
| Trading | long/short, hold between | long/cash hysteresis (primary) | different rule |
| Labels | finalized pivots only | not discussed | stricter here, kept |
| Costs / sizing | spread / fixed lot | none / all-in | replication adds costs, uses all-in |

### Protocol as implemented

50 tasks per symbol spread evenly over each symbol's history. Each task: train
504 bars, validate 60, test 60. SVR grid C {0.1, 1, 100} x gamma {100, 1, 1e-4}
(= 1/sigma^2) x epsilon {0.01, 0.05, 0.1}; thresholds on a 0.01 grid with
T_low < T_high. Degree pivots k = 10, window 8, TpRMSE selects both the SVR
hyper-parameters and the thresholds on validation. Trades are all-in, execute at the
next bar's open and pay the recorded spread. Both the paper's long/cash rule and a
long/short adaptation are simulated.

### Deviations from the paper

1. Instruments: 28 FX pairs/metals instead of the DJIA index.
2. Transaction costs: the spread is charged (the paper ignores friction).
3. Raw quote-currency prices (no USD conversion) - Sharpe and % returns are
   per-instrument scale-free, and this avoids the degenerate USD-base marking of
   RESULTS.md section 7.
4. Label finalization: training/validation labels are used only where they are final
   at the test start (pivots settled and a confirmation horizon old). The paper trains
   with hindsight over the whole segment; ours is stricter to exclude look-ahead.
5. Impact pivots: crossings have an unbounded horizon, so a 250-bar guard applies to
   label finalization (degree and momentum pivots are exact: k and w bars).
6. Normalization details the paper leaves open: prices min-max to [0, 1] per window;
   Fourier amplitude divided by the window length; phase of non-DC bins only; features
   not standardized (the RBF gamma grid spans the scale range instead).
7. The paper's printed oscillator formula is ambiguous (PDF extraction); we use
   (x - T)/(P - T), the only form consistent with Definition 4's stated 0-at-trough,
   1-at-peak behavior.
8. Threshold grid restricted to T_low < T_high.
9. Tasks with fewer than 5 labeled validation bars are skipped (6 of 50 at the very
   start of EURUSD's history).
10. Appendix A phase 2 considers every discarded same-type pivot between the
    same-type neighbors; phase 1 ties keep the first pivot.
11. sklearn gamma = 1/sigma^2 of the paper's kernel.

### Results (D1, 50 tasks per instrument)

Long/cash (the paper's rule), 28 instruments:

| Model | Mean OOS SR | Median OOS SR | Mean task SR | Mean task ret % | Symbols positive | Trades |
|---|---|---|---|---|---|---|
| ridge | +0.03 | -0.05 | +0.27 | +0.04 | 46% | 747 |
| SVR prices | +0.07 | +0.06 | +0.37 | +0.06 | 57% | 109 |
| SVR Fourier | +0.07 | +0.01 | +0.35 | +0.06 | 50% | 443 |
| SVR prices + Fourier | +0.03 | +0.04 | +0.28 | +0.01 | 54% | 154 |
| buy & hold | +0.14 | +0.11 | +0.18 | +0.40 | 68% | 1400 |

Long/short adaptation:

| Model | Mean OOS SR | Median OOS SR | Mean task SR | Mean task ret % | Symbols positive | Trades |
|---|---|---|---|---|---|---|
| ridge | -0.04 | -0.05 | -0.01 | -0.07 | 36% | 1148 |
| SVR prices | +0.06 | +0.02 | +0.26 | +0.07 | 54% | 153 |
| SVR Fourier | +0.00 | -0.01 | +0.08 | -0.02 | 50% | 691 |
| SVR prices + Fourier | -0.01 | -0.07 | +0.12 | -0.02 | 46% | 238 |
| buy & hold | +0.14 | +0.11 | +0.18 | +0.40 | 68% | 1400 |

Paired Wilcoxon signed-rank tests over the 28 per-symbol OOS Sharpes (long/cash;
long/short in the CSV): SVR both vs ridge p = 0.94, vs SVR prices p = 0.57, vs SVR
Fourier p = 0.27, vs buy & hold p = 0.12; ridge vs buy & hold p = 0.03 (buy & hold
significantly better); SVR prices vs buy & hold p = 0.40; SVR Fourier vs buy & hold
p = 0.37.

### Interpretation

- Fourier features add no incremental value: SVR Fourier equals SVR prices in mean
  OOS Sharpe (+0.07) and adding Fourier to prices does not improve on either.
- SVR does not beat our existing ridge in any comparison (all p >= 0.27).
- Nothing beats buy & hold; ridge (p = 0.03) and SVR long/short (p = 0.04) lose to it
  significantly.
- The SVR models trade rarely: 91 % of tasks have no trade at all (TpRMSE pushes the
  thresholds to extremes; median T_low = 0.0). When they do trade the per-task return
  is decent (+0.86 % for SVR both), but averaged over all tasks it is +0.01 % - this is
  exactly the empty-period caveat the paper itself raises in section 9.7.6.
- Consistency across instruments: 54 % of symbols positive for SVR both vs 68 % for
  buy & hold; per-symbol OOS Sharpe spans -0.50 to +0.59 - no stable group.
- EURUSD alone looked promising during validation (+0.26 vs +0.16 for buy & hold) and
  did not generalize - a reminder that single-instrument conclusions are noise.

Conclusion: no evidence that SVR or Fourier features provide incremental predictive
value over ridge, and no tradable edge after costs on this data.

## 13. SVR replication - corrected protocol and predictive-power audit

The section 12 replication was audited and corrected; full details, deviations and
numbers are in [RESEARCH_TP_SVR.md](RESEARCH_TP_SVR.md). Confirmed issues: the feature
at bar t included close[t] while the target was the oscillator at t; training and
validation labels shared one cutoff; tasks were independent windows without carried
equity; spreads were imputed from the full series; margin wipe-outs were not counted as
trades; long/short could not open a short from cash; the impact-pivot guard emptied the
validation segment. All are fixed and covered by 16 causality/leakage/accounting tests.

Corrected protocol: continuous non-overlapping 60-bar test windows (504/60/60), one
carried account per model, identical dates for every model and buy & hold, spreads paid.

Long/cash mean OOS Sharpe over 28 instruments: ridge +0.03, SVR prices +0.01, SVR
Fourier +0.04, SVR both +0.03, z-score mean reversion +0.07, buy & hold +0.10; no
pairwise difference is significant (Wilcoxon p >= 0.12).

Predictive power (independent of trading): information coefficients against executable
forward returns are indistinguishable from zero for every SVR variant (BH q = 0.98,
mean IC between -0.003 and +0.005 at horizons 1-20 bars). Only the z-score and 5-bar
momentum baselines show a small reversal effect (|IC| <= 0.035, q < 0.03). No predictor
shows continuation. Decile spreads are <= 0.06 % per 5 days and non-monotone.

Threshold selection is degenerate: SVR-both picks T_low = 0 in 67 % of windows, 67 % of
windows have tied minima and 96 % of those ties resolve to T_low = 0; the median SVR
prediction is nearly constant within a window (std 0.00), and 98 % of its values sit
above T_high - hence the near-absent trading activity.

A second baseline run after the follow-up audit fixes (section 14) is preserved as
`results/tp_svr_corrected_v2_D1.csv`: mean OOS Sharpe ridge +0.07, SVR prices +0.10, SVR
Fourier +0.02, SVR both +0.06, mean reversion +0.08, buy & hold +0.10, with no
significant pairwise difference. SVR information coefficients remain indistinguishable
from zero (BH q >= 0.51).

## 14. Conditional mean reversion

Full report: [RESEARCH_CONDITIONAL_MEAN_REVERSION.md](RESEARCH_CONDITIONAL_MEAN_REVERSION.md).
Six reported bugs were confirmed and fixed with regression tests (provisional downswing
inversion, dropped window-boundary signals, spread overwriting, post-wipeout trades,
range-minimum queries, baseline date alignment); three more were found and fixed in the
new analysis code.

Findings: the 96-bar z-score has a small but consistent negative IC against executable
forward returns at every horizon from 1 to 40 bars (mean -0.005 to -0.038; the BH q
values quoted here used an invalid |IC|-as-p-value correction - valid aggregate tests in
section 15), strongest in trending/volatile regimes (-0.065/-0.073).
~60 % of +-2 z extremes never revert within 40 bars; excursions are symmetric
(MAE -2.7 %, MFE +2.6 %). The best portfolio (equal-weight long-only, exit at z >= 0)
reaches Sharpe +0.04 with a -14 % drawdown, falling to +0.02 at twice the spread, and
the IC flips sign before 1999. Statistically detectable reversal, no economic edge.

## 15. Regime-dependent mean reversion vs momentum

Protocol frozen before the experiments: RESEARCH_PROTOCOL_REGIME.md. Findings:
RESEARCH_REGIME_ALPHA.md. Bug fixes this round: BUG_FIX_REPORT.md. Results:
results/regime_alpha_v1/.

- Valid aggregate tests replace the invalid |IC|-as-p correction of section 14:
  Fisher-combined per-instrument HAC p-values, BH, and a synchronized
  calendar-time block bootstrap (125/250/500-bar sensitivity). With valid tests the
  20-bar reversal IC no longer has a bootstrap CI excluding zero (p_boot 0.052);
  horizons 10/15/30/40 survive at q <= 0.04.
- Regime matrix at 20 bars (ER tercile x vol tercile): strong trend x high vol
  IC -0.148 (q = 0.000), strong x medium -0.091 (q = 0.009), medium x medium -0.042
  (q = 0.096); weak-trend cells are flat or positive. The reversal relation is
  regime-dependent and concentrated in strong-trend, high-volatility conditions.
- Controlled families on identical +-2 crossing events (fixed 20-bar hold, net of
  spread): none is significant after BH (all q ~ 0.99). Mean-reversion families show
  positive medians and win rates above 50 % but negative means (tail losses);
  momentum families are flat to negative. The best mean net return is +0.004 %.
- Deferred, with the protocol frozen: walk-forward adaptive switching, portfolio
  construction, DSR/PSR robustness and the EURUSD momentum case study.

## Reproduction

```powershell
pip install -r requirements.txt
python scripts\update_data.py                     # refresh data (MT5 terminal must run)
python scripts\sweep.py --strategy meanrev --timeframe D1 --symbols <SYMS>
python scripts\deflated_sharpe.py --strategy momentum --timeframe D1
python scripts\walkforward.py --strategy meanrev --timeframe D1 --units 10000
python scripts\pairs.py --timeframe D1 --walkforward
python scripts\tp_svr_replication.py --symbols EURUSD        # SVR turning-point replication
python -m pytest scripts\test_causality.py -q    # causality tests
```

Notes: the MT5 Python package treats plain `datetime` arguments as local time but
`pd.Timestamp` as UTC - always pass `pd.Timestamp`.

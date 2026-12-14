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

## Reproduction

```powershell
pip install -r requirements.txt
python scripts\update_data.py                     # refresh data (MT5 terminal must run)
python scripts\sweep.py --strategy meanrev --timeframe D1 --symbols <SYMS>
python scripts\deflated_sharpe.py --strategy momentum --timeframe D1
python scripts\walkforward.py --strategy meanrev --timeframe D1 --units 10000
python scripts\pairs.py --timeframe D1 --walkforward
```

Notes: the MT5 Python package treats plain `datetime` arguments as local time but
`pd.Timestamp` as UTC - always pass `pd.Timestamp`.

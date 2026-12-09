# Experiment log

Backtest results on Exness MT5 data, all 28 instruments (26 FX pairs + XAUUSD + XAGUSD).
Generated 2026-12-09.

> Every number here is in-sample unless stated otherwise. Parameter grids were searched
> after seeing results, so winners are optimistic estimates, not expected future returns.

## Data

| Timeframe | History | Bars per symbol |
|---|---|---|
| M15 | 2024-12 -> now | ~49,700 |
| H1 | 2010-10 -> now | 17,000 .. 100,000 |
| H4 | 1971 -> now | 4,700 .. 52,000 |
| D1 | 1971 -> now | 915 .. 15,800 |

All 28 symbols have all four timeframes. Downloaded with
`python scripts/update_data.py --timeframe <TF>`; raw CSVs stay out of git.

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
| meanrev H4 | 130 | +0.73 | +0.06 | 46% | -0.01 | 10/28 |
| meanrev M15 | 130 | +0.62 | +0.07 | 45% | +0.00 | 13/28 |
| meanrev H1 | 130 | +0.71 | -0.10 | 42% | -0.01 | 11/28 |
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
reversion keeps a non-negative test Sharpe, best on D1 (+0.16, 17 of 28 symbols
positive), and even that is far below its in-sample promise. Momentum and the
regime variant fail walk-forward at every timeframe. Fold-level data:
`results/wfo_*.csv`.

## 6. Complete grids

Full per-symbol grids (Sharpe for every parameter combination) are in `results/`:

- mean reversion: `grid_meanrev_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum: `grid_momentum_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum + regime: `grid_momentum_regime_H1.md`, `_H4.md`, `_D1.md`
- matching `sweep_*.csv` files with every metric (return, drawdown, trades, costs, blown flag)
- walk-forward fold data: `wfo_*.csv`

## 7. Data quality notes

- EURUSD M15 has 3 intraday holes (2025-01-03 1h; 2025-04-02 30m; 2025-04-17 30m). They are
  also missing at the broker, so they cannot be repaired.
- Old broker history contains zero spreads (e.g. XAUUSD H1 before ~2015); the backtester
  floors those at the symbol's median spread instead of assuming free trades.

## 8. Engineering checks

- Buy-and-hold through the engine reproduces `close[-1] - open[0] - spread` exactly.
- No look-ahead: signals execute on the next bar's open; swing points are confirmed `k` bars late.
- The updater is idempotent: a second run leaves every CSV byte-identical.

## Reproduction

```powershell
pip install -r requirements.txt
python scripts\update_data.py                     # refresh data (MT5 terminal must run)
python scripts\sweep.py --strategy meanrev --timeframe D1 --symbols <SYMS>
python scripts\deflated_sharpe.py --strategy momentum --timeframe D1
python scripts\walkforward.py --strategy meanrev --timeframe D1 --units 10000
```

Notes: the MT5 Python package treats plain `datetime` arguments as local time but
`pd.Timestamp` as UTC - always pass `pd.Timestamp`.

# Experiment log

Backtest results on Exness MT5 data, all 28 instruments (26 FX pairs + XAUUSD + XAGUSD).
Generated 2026-12-09.

> Every number here is in-sample. Parameter grids were searched after seeing results,
> so winners are optimistic estimates, not expected future returns.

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
on D1 has the largest share of survivors. The cross-asset means above are more
trustworthy than any single winner, and walk-forward validation is still required.

## 5. Complete grids

Full per-symbol grids (Sharpe for every parameter combination) are in `results/`:

- mean reversion: `grid_meanrev_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum: `grid_momentum_M15.md`, `_H1.md`, `_H4.md`, `_D1.md`
- momentum + regime: `grid_momentum_regime_H1.md`, `_H4.md`, `_D1.md`
- matching `sweep_*.csv` files with every metric (return, drawdown, trades, costs, blown flag)

## 6. Data quality notes

- EURUSD M15 has 3 intraday holes (2025-01-03 1h; 2025-04-02 30m; 2025-04-17 30m). They are
  also missing at the broker, so they cannot be repaired.
- Old broker history contains zero spreads (e.g. XAUUSD H1 before ~2015); the backtester
  floors those at the symbol's median spread instead of assuming free trades.

## 7. Engineering checks

- Buy-and-hold through the engine reproduces `close[-1] - open[0] - spread` exactly.
- No look-ahead: signals execute on the next bar's open; swing points are confirmed `k` bars late.
- The updater is idempotent: a second run leaves every CSV byte-identical.

## Reproduction

```powershell
pip install -r requirements.txt
python scripts\update_data.py                     # refresh data (MT5 terminal must run)
python scripts\sweep.py --strategy meanrev --timeframe D1 --symbols <SYMS>
python scripts\sweep.py --strategy momentum_regime --timeframe H1 --symbols <SYMS>
python scripts\deflated_sharpe.py --strategy momentum --timeframe D1
```

Notes: the MT5 Python package treats plain `datetime` arguments as local time but
`pd.Timestamp` as UTC - always pass `pd.Timestamp`.

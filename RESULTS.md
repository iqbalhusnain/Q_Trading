# Experiment log

Backtest results on Exness MT5 data, all 28 instruments (26 FX pairs + XAUUSD + XAGUSD).
Generated 2026-12-08.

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

## 1. Mean reversion (EURUSD, M15)

`python scripts\sweep.py` (grid: window {48, 96, 192} x entry {1.0, 1.5, 2.0, 2.5, 3.0} x exit {0.0, 0.5, 1.0})

| window | entry | exit | Sharpe | Return % | Max DD % | Trades | Costs |
|---|---|---|---|---|---|---|---|
| 192 | 3.0 | 0.0 | 0.75 | 75.6 | -38.7 | 289 | 1,955 |
| 192 | 1.5 | 0.5 | 0.68 | 70.9 | -45.5 | 931 | 6,495 |
| 96 | 2.0 | 1.0 | 0.64 | 51.5 | -31.3 | 1,478 | 10,153 |
| 96 | 2.0 | 0.5 (default) | 0.41 | 22.5 | -43.0 | 1,230 | 8,608 |

Cost sensitivity (default, `--spread-mult 2`): +22.5 % -> -22.8 % Sharpe 0.41 -> 0.07.
The winners mostly trade less, avoiding spread drag.

## 2. Momentum vs timeframe (all 28 assets)

MA crossover, grid fast {8, 16, 32} x slow {32, 64, 128}. Value = mean Sharpe over the
28 assets at the best grid point (blown accounts excluded).

| Timeframe | Best mean Sharpe | Combo |
|---|---|---|
| M15 (EURUSD only, earlier) | -0.69 | 16/64 |
| H1 | -0.36 | 16/128 |
| H4 | +0.43 | 16/128 |
| D1 | +0.46 | 16/64 |

Momentum is too noisy on M15; it works from H4 upward. Higher timeframes also mean far
fewer trades, so spread costs shrink from ~6,600 to a few hundred per run.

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

The regime filter helps exactly where momentum is otherwise broken (H1, noisy
intraday data) and is neutral-to-harmful on H4/D1 where plain momentum already works.
On the 2-year M15 slice, the filter also cut time-in-market (99.9 % -> 45 %) and max
drawdown (-62 % -> -53 %) for EURUSD.

## 4. Complete grids

The full per-symbol grids (Sharpe for every parameter combination) are in `results/`:

- `grid_momentum_H1.md`, `grid_momentum_H4.md`, `grid_momentum_D1.md`
- `grid_momentum_regime_H1.md`, `grid_momentum_regime_H4.md`, `grid_momentum_regime_D1.md`
- matching `sweep_*.csv` files with every metric (return, drawdown, trades, costs, blown flag)

## 5. Data quality notes

- EURUSD M15 has 3 intraday holes (2025-01-03 1h; 2025-04-02 30m; 2025-04-17 30m). They are
  also missing at the broker, so they cannot be repaired.
- Old broker history contains zero spreads (e.g. XAUUSD H1 before ~2015); the backtester
  floors those at the symbol's median spread instead of assuming free trades.

## 6. Engineering checks

- Buy-and-hold through the engine reproduces `close[-1] - open[0] - spread` exactly.
- No look-ahead: signals execute on the next bar's open; swing points are confirmed `k` bars late.
- The updater is idempotent: a second run leaves every CSV byte-identical.

## Reproduction

```powershell
pip install -r requirements.txt
python scripts\update_data.py                     # refresh data (MT5 terminal must run)
python scripts\sweep.py --strategy momentum --timeframe H4 --symbols <SYMS>
python scripts\sweep.py --strategy momentum_regime --timeframe H1 --symbols <SYMS>
```

Notes: the MT5 Python package treats plain `datetime` arguments as local time but
`pd.Timestamp` as UTC - always pass `pd.Timestamp`.

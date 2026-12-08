# Experiment log

In-sample backtest results on Exness MT5 data. Reproduce any row with the command shown.
Generated 2026-12-08.

Data: M15 candles, 2024-12-04 -> 2026-12-08 (EURUSD: 49,892 bars).
Backtests: 1 lot (100,000 units for FX, 100 oz for gold), 10,000 starting equity, spread taken
from the data. Metrics: annualized Sharpe from daily equity returns, max drawdown, trade count,
total spread costs.

> Every number below is in-sample. Parameter grids were searched *after* seeing results, so
> the winners are optimistic estimates, not expected future performance.

## 1. Data quality (EURUSD M15)

`python scripts\data_checks.py`

- 49,704 rows, sorted, no duplicate timestamps
- 3 genuine intraday holes: 2025-01-03 (1h), 2025-04-02 (30m), 2025-04-17 (30m).
  They are also missing in the broker history, so they cannot be repaired from MT5.
- Broker M15 history goes back to roughly 2022-12-01 (~100k bars).

## 2. Mean reversion, EURUSD M15

`python scripts\sweep.py` (grid: window {48, 96, 192} x entry {1.0, 1.5, 2.0, 2.5, 3.0} x exit {0.0, 0.5, 1.0})

| window | entry | exit | Sharpe | Return % | Max DD % | Trades | Costs |
|---|---|---|---|---|---|---|---|
| 192 | 3.0 | 0.0 | 0.75 | 75.6 | -38.7 | 289 | 1,955 |
| 192 | 1.5 | 0.5 | 0.68 | 70.9 | -45.5 | 931 | 6,495 |
| 96 | 2.0 | 1.0 | 0.64 | 51.5 | -31.3 | 1,478 | 10,153 |
| 192 | 2.0 | 0.0 | 0.53 | 37.4 | -63.0 | 545 | 3,858 |
| 96 | 2.0 | 0.5 (default) | 0.41 | 22.5 | -43.0 | 1,230 | 8,608 |

Cost sensitivity of the default:

| Run | Return % | Sharpe | Costs |
|---|---|---|---|
| default spread | 22.5 | 0.41 | 8,608 |
| `--spread-mult 2` (double spread) | -22.8 | 0.07 | 17,216 |

Takeaway: the strategy is highly sensitive to costs. The winners mostly trade less often,
which avoids spread drag.

## 3. Momentum, EURUSD

`python scripts\run_backtest.py --strategy momentum --timeframe <TF>`
`python scripts\sweep.py --strategy momentum --timeframe <TF>` (grid: fast {8, 16, 32} x slow {32, 64, 128})

Default parameters (fast 16, slow 64):

| Timeframe | Bars | Return % | Sharpe | Max DD % | Trades | Costs |
|---|---|---|---|---|---|---|
| M15 | 49,892 | -100.0 (blown) | -0.69 | -100.0 | 449 | 6,584 |
| H1 | 12,475 | 150.2 | 1.17 | -28.4 | 225 | 3,149 |
| H4 | 3,229 | -27.0 | 0.23 | -82.5 | 63 | 912 |

Best grid point per timeframe:

| Timeframe | fast | slow | Sharpe | Return % | Max DD % | Trades | Grid quality |
|---|---|---|---|---|---|---|---|
| M15 | 16 | 128 | -0.12 | -51.7 | -79.1 | 604 | every point loses |
| H1 | 16 | 64 | 1.17 | 150.2 | -28.4 | 225 | mostly positive (0.18 .. 1.17) |
| H4 | 32 | 128 | 0.61 | 61.6 | -47.5 | 31 | mixed: 3 of 9 blow up |

Takeaway: M15 is too noisy for an MA-cross momentum rule; H1 has both enough history and much
lower cost drag; H4 has too few bars (30-130 trades per run) to trust either way.

## 4. Momentum, XAUUSD M15

`python scripts\sweep.py --strategy momentum --symbols XAUUSD --units <U>`

- `--units 100000` (default, ~1000 lots of gold): all 9 grid points blow the account.
- `--units 100` (1 lot of gold, 40x leverage on 10k): best 16/64 -> Sharpe 2.14, +3315 %, DD -38.9 %, 895 trades, 25,045 costs.
  2 of 9 points still blow up; best-2 are 16/64 and 32/128 (Sharpe 2.13).

Takeaway: position size dominates on volatile instruments. The impressive return at 40x leverage
is not a realistic strategy result.

## 5. Engineering checks

- Buy-and-hold through the engine reproduces `close[-1] - open[0] - spread` exactly.
- Signals are executed on the next bar's open (no look-ahead).
- Re-running the updater twice leaves CSV files byte-identical (idempotent).

## Reproduction notes

- Raw artifacts (sweep CSVs, heatmaps, equity curves) are generated in `reports/`, which is
  kept out of git. Every table above can be regenerated with the commands shown.
- The MT5 Python package interprets plain `datetime` arguments as local time but
  `pd.Timestamp` as UTC - always pass `pd.Timestamp` to it.

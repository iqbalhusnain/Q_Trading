# Q_Trading

Learning quantitative trading by working through *Quantitative Trading* by Ernest P. Chan, applied to 15-minute FX and metals data from MetaTrader 5.

## Data

- Symbols: 26 FX pairs plus XAUUSD and XAGUSD (28 instruments)
- Timeframes: M15, H1, H4 and D1 candles, downloaded from a personal research account
  at Exness through the MetaTrader 5 Python API as
  `datetime,open,high,low,close,volume,spread,real_volume`
- Raw CSVs live in `m15_data/` locally and are **not committed or redistributed**.
  `scripts/update_data.py` can append missing candles to an existing file, download a
  symbol's full history when the file is missing, or deepen old history with `--since`.

## Roadmap

| Stage | Topic | Book theme |
|---|---|---|
| 0 | Repo, tooling, data pipeline | - |
| 1 | Data updater and data quality checks | - |
| 2 | Backtesting engine with realistic costs | Backtesting |
| 3 | Mean reversion strategies | Mean reversion |
| 4 | Momentum and pairs trading | Momentum, pairs |
| 5 | Position sizing and risk management | Money and risk management |
| 6 | Performance evaluation and walk-forward testing | Evaluating results |

Backtest results and findings live in [RESULTS.md](RESULTS.md).

## Setup

```powershell
pip install -r requirements.txt
```

## Updating data

```powershell
python scripts/update_data.py                    # append missing candles to every CSV
python scripts/update_data.py --symbols EURUSD   # one symbol (downloads full history if the file is missing)
python scripts/update_data.py --full             # re-download the whole available history
python scripts/update_data.py --repair           # re-fetch suspicious intraday holes
```

The MetaTrader 5 terminal must be running and logged in. The CSVs stay in `m15_data/` and out of git.

## Project layout

```
m15_data/            # local-only CSV data, M15/H1/H4/D1 (gitignored)
scripts/
  update_data.py     # MT5 -> CSV updater
  data_checks.py     # data quality report
  explore_mt5.py     # scratchpad for the MT5 API
  backtest.py        # bar-by-bar backtesting engine
  strategies.py      # signal generators (mean reversion, momentum, regime filters)
  run_backtest.py    # single backtest runner
  sweep.py           # parameter grid search
  walkforward.py     # anchored walk-forward validation
  deflated_sharpe.py # multiple-testing correction (Deflated Sharpe Ratio)
  pairs.py           # pairs trading: cointegration scan + walk-forward
  tp_oscillator.py   # TP pivots (degree/momentum/impact), Appendix A alternation
  tp_svr.py          # SVR turning-point replication (TpRMSE, rolling protocol)
  test_causality.py  # causality tests for the turning-point pipeline
results/             # full sweep results (CSV + grid tables)
reports/             # local-only plots (gitignored)
```

## Data source and disclaimer

Historical candles were downloaded for personal research from an Exness MetaTrader 5
account using the `MetaTrader5` Python package. This project is not affiliated with,
endorsed by, or sponsored by Exness or MetaQuotes; their names and products belong to
them. No broker market data is redistributed - only the download script and derived
statistics are published. Nothing here is investment advice.

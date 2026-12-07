# Q_Trading

Learning quantitative trading by working through *Quantitative Trading* by Ernest P. Chan, applied to 15-minute FX and metals data from MetaTrader 5.

## Data

- Symbols: 26 FX pairs plus XAUUSD and XAGUSD (28 instruments)
- Timeframe: M15 candles, exported from MT5 as
  `datetime,open,high,low,close,volume,spread,real_volume`
- Raw CSVs live in `m15_data/` locally and are **not committed**. `scripts/update_data.py` can append missing candles to an existing file or download a symbol's full history when the file is missing.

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

## Setup

```powershell
pip install -r requirements.txt
```

## Project layout

```
m15_data/          # local-only CSV data (gitignored)
scripts/           # data pipeline utilities
```

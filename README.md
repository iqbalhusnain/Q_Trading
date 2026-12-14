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
  strategies.py      # signals including the original ridge TP oscillator
  tp_svr.py          # turning-point labels, RBF SVR and validation by TpRMSE
  run_tp_svr.py      # rolling long/cash experiment with buy-and-hold comparison
  tp_svr_replication.py  # 28-instrument SVR/ridge/Fourier comparison (paper protocol)
  run_backtest.py    # single backtest runner
  sweep.py           # parameter grid search
  walkforward.py     # anchored walk-forward validation
  deflated_sharpe.py # multiple-testing correction (Deflated Sharpe Ratio)
  pairs.py           # pairs trading: cointegration scan + walk-forward
  tp_oscillator.py   # TP pivots (degree/momentum/impact), Appendix A alternation
  test_causality.py  # causality tests for the turning-point pipeline
results/             # full sweep results (CSV + grid tables)
reports/             # local-only plots (gitignored)
```

## Turning points with support vector regression

This is a separate implementation of the trading experiment in
[El-Yaniv & Faynburd, arXiv:1209.0127](https://arxiv.org/pdf/1209.0127).
The existing `tp_oscillator` uses ridge regression and long/short targets.
Use the dedicated runner below for SVR. It performs its own time splits
and model selection, so it does not need a second sweep or walk-forward pass.

Run from the repository root with local `m15_data/EURUSD_D1.csv` candles.
On a machine with CSVs already available, only NumPy, pandas, matplotlib
and scikit-learn are needed for this experiment.

```powershell
python scripts/run_tp_svr.py --symbols EURUSD --timeframe D1
python scripts/run_tp_svr.py --symbols EURUSD --timeframe D1 --prices-only
python scripts/run_tp_svr.py --symbols EURUSD --spread-mult 2 --output double_spread
python -m unittest discover -s tests -v
```

Start with D1. Each usable block fits 27 models per instrument. Shorter
timeframes keep the lengths in **bars**, which changes the economic horizon.
Multiple instruments can be passed to `--symbols` and are evaluated separately.

### How the experiment works

1. At decision bar `t`, use the eight closes ending at `t-1` to estimate the
   oscillator at `t`. Min-max scale each window, then append the non-DC real
   FFT magnitudes divided by window length and phases mapped to [0, 1].
   Constant windows map to zero. `--prices-only` removes the Fourier features.
2. For each rolling block, construct retrospective labels **separately** in
   504 training and 60 validation bars. Retain the strongest consecutive
   pivot of each type. Scale each bracketed price by (price − trough) /
   (peak − trough), clipped to [0, 1]. This follows the stated endpoints
   of equation 1 despite its printed numerator. Exclude unbracketed bars.
   Default pivots are strict local extrema of degree 10. Alternatives are
   `--pivot impact --move 0.02` and `--pivot momentum --move 0.02 --horizon 6`.
   Both apply a percentage change relative to the pivot price.
3. Fit RBF epsilon-SVR on training only. Use the section 9.5 grid for C,
   sigma and epsilon, with gamma = 1 / sigma². Choose the model and ordered
   low/high thresholds (step 0.01) by unweighted validation TpRMSE.
   Keep that fit frozen for the next 60 test bars. Change segment sizes with
   `--train`, `--validation`, `--test` and the history length with `--window`.
4. Below the lower threshold, invest all cash at the next open plus spread.
   Above the upper threshold, sell at the next bid open. Otherwise hold.
   Positions carry across blocks. When either labelled segment lacks a
   peak or trough, the block targets cash at the next open. Idle days
   remain in the continuous daily Sharpe calculation.
5. Buy-and-hold starts at the same first eligible ask. Both accounts start
   with 10,000 **quote currency** units and end marked at bid. Using native
   quotes keeps the FX series intact, including USD-base pairs. Returns
   exclude financing, swap, commission and slippage beyond spread. The
   model assumes fractional units and treats recorded bar spread as an
   execution estimate. Missing or zero spreads use the median of earlier
   positive observations. If none exist, supply an explicit fallback such as
   `--missing-spread 10` for a one-pip assumption on five-digit EURUSD.
   The option replaces all missing spreads in MT5 points.

Under `reports/tp_svr_degree/` (or `reports/tp_svr_degree_prices/`), each
symbol gets the run configuration, summary, fold dates and selected parameters,
and a time series of decisions, predictions and equity. The first path row is
the initial decision before the first eligible fill. Use a unique `--output`
name to keep alternative runs. See the [public-data check](RESULTS.md#11-turning-point-svr)
for an example and limitations.

## Data source and disclaimer

Historical candles were downloaded for personal research from an Exness MetaTrader 5
account using the `MetaTrader5` Python package. This project is not affiliated with,
endorsed by, or sponsored by Exness or MetaQuotes; their names and products belong to
them. No broker market data is redistributed - only the download script and derived
statistics are published. Nothing here is investment advice.

"""Run a strategy backtest on one symbol and save an equity plot.

Examples:
    python scripts/run_backtest.py
    python scripts/run_backtest.py --symbol XAUUSD --strategy momentum
    python scripts/run_backtest.py --strategy meanrev --window 96 --entry 2 --exit 0.5
    python scripts/run_backtest.py --spread-mult 2
"""
import argparse
from pathlib import Path

import pandas as pd

from backtest import (BARS_PER_YEAR, RESAMPLE_RULES, format_stats, plot_equity,
                      resample_candles, run_backtest)
from strategies import mean_reversion_zscore, momentum_ma

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "m15_data"
REPORT_DIR = ROOT / "reports"

# Price value of one spread point, per symbol (from MT5 symbol_info().point).
POINTS = {
    "AUDCAD": 1e-05, "AUDCHF": 1e-05, "AUDJPY": 0.001, "AUDNZD": 1e-05,
    "AUDUSD": 1e-05, "CADCHF": 1e-05, "CADJPY": 0.001, "CHFJPY": 0.001,
    "EURAUD": 1e-05, "EURCHF": 1e-05, "EURGBP": 1e-05, "EURJPY": 0.001,
    "EURNZD": 1e-05, "EURUSD": 1e-05, "GBPAUD": 1e-05, "GBPCHF": 1e-05,
    "GBPJPY": 0.001, "GBPNZD": 1e-05, "GBPUSD": 1e-05, "NZDCAD": 1e-05,
    "NZDCHF": 1e-05, "NZDJPY": 0.001, "NZDUSD": 1e-05, "USDCAD": 1e-05,
    "USDCHF": 1e-05, "USDJPY": 0.001, "XAGUSD": 0.001, "XAUUSD": 0.001,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbol", default="EURUSD", choices=sorted(POINTS))
    parser.add_argument("--timeframe", default="M15", choices=["M15", "H1", "H4"])
    parser.add_argument("--strategy", default="meanrev", choices=["meanrev", "momentum"])
    parser.add_argument("--window", type=int, default=96, help="rolling window in bars (meanrev)")
    parser.add_argument("--entry", type=float, default=2.0, help="z-score entry threshold (meanrev)")
    parser.add_argument("--exit", type=float, default=0.5, help="z-score exit threshold (meanrev)")
    parser.add_argument("--fast", type=int, default=16, help="fast MA in bars (momentum)")
    parser.add_argument("--slow", type=int, default=64, help="slow MA in bars (momentum)")
    parser.add_argument("--units", type=float, default=100000.0,
                        help="position size when the signal is 1 (100000 = 1 lot)")
    parser.add_argument("--equity", type=float, default=10000.0, help="starting equity")
    parser.add_argument("--spread-mult", type=float, default=1.0,
                        help="stress-test factor applied to the spread")
    args = parser.parse_args()

    df = pd.read_csv(DATA_DIR / f"{args.symbol}_M15.csv", parse_dates=["datetime"])
    if args.timeframe != "M15":
        df = resample_candles(df, RESAMPLE_RULES[args.timeframe])

    if args.strategy == "meanrev":
        target = mean_reversion_zscore(df, window=args.window, entry=args.entry, exit=args.exit)
    else:
        target = momentum_ma(df, fast=args.fast, slow=args.slow)

    eq, stats = run_backtest(df, target, units=args.units, point=POINTS[args.symbol],
                             initial_equity=args.equity, spread_mult=args.spread_mult,
                             bars_per_year=BARS_PER_YEAR[args.timeframe])

    print(f"{args.symbol} / {args.strategy} / {args.timeframe}  {df['datetime'].min()} -> "
          f"{df['datetime'].max()}  ({len(df):,} bars)")
    print(format_stats(stats))

    REPORT_DIR.mkdir(exist_ok=True)
    out = REPORT_DIR / f"{args.symbol}_{args.strategy}_{args.timeframe}.png"
    plot_equity(eq, f"{args.symbol} {args.strategy}", out)
    print(f"\nsaved {out}")


if __name__ == "__main__":
    main()

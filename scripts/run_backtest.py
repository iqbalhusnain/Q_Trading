"""Run a strategy backtest on one symbol and save an equity plot.

Prices are converted to USD before the simulation so P&L is comparable across
instruments (JPY, CHF, CAD, ... quoted pairs included).

Examples:
    python scripts/run_backtest.py
    python scripts/run_backtest.py --symbol XAUUSD --strategy momentum --timeframe H4
    python scripts/run_backtest.py --strategy meanrev --window 96 --entry 2 --exit 0.5
    python scripts/run_backtest.py --spread-mult 2
"""
import argparse
from pathlib import Path

import pandas as pd

from backtest import (BARS_PER_YEAR, RESAMPLE_RULES, format_stats, plot_equity,
                      resample_candles, run_backtest)
from strategies import (mean_reversion_zscore, meanrev_regime, momentum_ma,
                        momentum_regime, tp_oscillator_strategy)

STRATEGIES = {
    "meanrev": lambda df, a: mean_reversion_zscore(df, window=a.window, entry=a.entry, exit=a.exit),
    "momentum": lambda df, a: momentum_ma(df, fast=a.fast, slow=a.slow),
    "meanrev_regime": lambda df, a: meanrev_regime(df, window=a.window, entry=a.entry,
                                                   exit=a.exit, k=a.k),
    "momentum_regime": lambda df, a: momentum_regime(df, fast=a.fast, slow=a.slow, k=a.k),
    "tp_oscillator": lambda df, a: tp_oscillator_strategy(df, window=a.window, k=a.k,
                                                         entry=a.entry, exit=a.exit),
}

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

# One lot in instrument units: 100k base currency for FX, 100 oz gold, 5000 oz silver.
LOT_UNITS = {"XAUUSD": 100.0, "XAGUSD": 5000.0}
DEFAULT_LOT = 100000.0


def lot_units(symbol):
    return LOT_UNITS.get(symbol, DEFAULT_LOT)


def load_candles(symbol, timeframe="M15"):
    """Native <SYMBOL>_<TF>.csv when it exists, otherwise resample the M15 file."""
    native = DATA_DIR / f"{symbol}_{timeframe}.csv"
    if timeframe != "M15" and native.exists():
        return pd.read_csv(native, parse_dates=["datetime"])
    df = pd.read_csv(DATA_DIR / f"{symbol}_M15.csv", parse_dates=["datetime"])
    if timeframe != "M15":
        df = resample_candles(df, RESAMPLE_RULES[timeframe])
    return df


def quote_to_usd(symbol, timeframe, index):
    """USD value of one unit of the symbol's quote currency, aligned to index.

    EURUSD -> None (already USD); USDJPY -> 1/USDJPY; AUDJPY -> 1/USDJPY;
    NZDCAD -> 1/USDCAD; AUDNZD -> NZDUSD; ...
    """
    quote = symbol[3:6]
    if quote == "USD":
        return None
    pair = next((p for p in (f"USD{quote}", f"{quote}USD")
                 if (DATA_DIR / f"{p}_{timeframe}.csv").exists()), None)
    if pair is None:
        raise RuntimeError(f"cannot convert {quote} to USD: no USD{quote} or {quote}USD data")
    close = load_candles(pair, timeframe).set_index("datetime")["close"]
    rate = close.reindex(index, method="ffill").bfill()
    return 1 / rate if pair.startswith("USD") else rate


def prepare_candles(symbol, timeframe="M15"):
    """Candles with OHLC converted to USD, plus the quote->USD rate (for costs).

    Zero spreads (missing in old broker history) are floored at the symbol's
    median spread so costs are never silently zero.
    """
    df = load_candles(symbol, timeframe)
    fx = quote_to_usd(symbol, timeframe, df["datetime"])
    if fx is not None:
        for col in ("open", "high", "low", "close"):
            df[col] = df[col] * fx.to_numpy()
    zero = df["spread"] <= 0
    if zero.any():
        df.loc[zero, "spread"] = df["spread"].median()
    return df, fx


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbol", default="EURUSD", choices=sorted(POINTS))
    parser.add_argument("--timeframe", default="M15", choices=sorted(BARS_PER_YEAR))
    parser.add_argument("--strategy", default="meanrev", choices=sorted(STRATEGIES))
    parser.add_argument("--window", type=int, default=96, help="rolling window in bars (meanrev)")
    parser.add_argument("--entry", type=float, default=2.0, help="z-score entry threshold (meanrev)")
    parser.add_argument("--exit", type=float, default=0.5, help="z-score exit threshold (meanrev)")
    parser.add_argument("--fast", type=int, default=16, help="fast MA in bars (momentum)")
    parser.add_argument("--slow", type=int, default=64, help="slow MA in bars (momentum)")
    parser.add_argument("--k", type=int, default=12, help="swing half-window in bars (regime)")
    parser.add_argument("--units", type=float, help="position size when the signal is 1 (default: one lot)")
    parser.add_argument("--equity", type=float, default=10000.0, help="starting equity")
    parser.add_argument("--spread-mult", type=float, default=1.0,
                        help="stress-test factor applied to the spread")
    args = parser.parse_args()

    df, fx = prepare_candles(args.symbol, args.timeframe)
    units = args.units if args.units is not None else lot_units(args.symbol)
    target = STRATEGIES[args.strategy](df, args)

    eq, stats = run_backtest(df, target, units=units, point=POINTS[args.symbol], fx=fx,
                             initial_equity=args.equity, spread_mult=args.spread_mult,
                             bars_per_year=BARS_PER_YEAR[args.timeframe])

    print(f"{args.symbol} / {args.strategy} / {args.timeframe}  {df['datetime'].min()} -> "
          f"{df['datetime'].max()}  ({len(df):,} bars, {units:,.0f} units)")
    print(format_stats(stats))

    REPORT_DIR.mkdir(exist_ok=True)
    out = REPORT_DIR / f"{args.symbol}_{args.strategy}_{args.timeframe}.png"
    plot_equity(eq, f"{args.symbol} {args.strategy} {args.timeframe}", out)
    print(f"\nsaved {out}")


if __name__ == "__main__":
    main()

"""Anchored walk-forward test: re-select parameters on the past, trade the future.

For each symbol and fold:
  * pick the grid combo with the best Sharpe on all data before the fold (train),
  * apply it to the next fixed-length test window (unseen data),
then stitch every test window into one out-of-sample return series per symbol.

This is the honest answer to "does the edge survive parameter re-selection?":
the in-sample sweep can always find a winner; walk-forward forces the winner to
be chosen without seeing the future.

Usage:
    python scripts/walkforward.py --strategy meanrev --timeframe D1
    python scripts/walkforward.py --strategy momentum --timeframe H4 --folds 5
    python scripts/walkforward.py --strategy meanrev --timeframe H1 --symbols EURUSD XAUUSD
"""
import argparse
import math
from pathlib import Path

import pandas as pd

from backtest import BARS_PER_YEAR, run_backtest
from run_backtest import DATA_DIR, POINTS, STRATEGIES, lot_units, prepare_candles
from sweep import combinations

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
TRADING_DAYS = 252


def sharpe_of(returns):
    if len(returns) < 20 or returns.std() == 0:
        return float("-inf")
    return returns.mean() / returns.std() * math.sqrt(TRADING_DAYS)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strategy", required=True,
                        choices=["meanrev", "momentum", "meanrev_regime", "momentum_regime",
                                 "tp_oscillator"])
    parser.add_argument("--timeframe", required=True, choices=sorted(BARS_PER_YEAR))
    parser.add_argument("--symbols", nargs="+", choices=sorted(POINTS))
    parser.add_argument("--folds", type=int, default=5, help="number of test windows")
    parser.add_argument("--train-frac", type=float, default=0.5,
                        help="share of history reserved for the first training window")
    parser.add_argument("--units", type=float,
                        help="position size when the signal is 1 (default: one lot)")
    parser.add_argument("--equity", type=float, default=10000.0, help="starting equity")
    # same grid knobs as sweep.py
    parser.add_argument("--windows", nargs="+", type=int, default=[48, 96, 192])
    parser.add_argument("--entries", nargs="+", type=float, default=[1.0, 1.5, 2.0, 2.5, 3.0])
    parser.add_argument("--exits", nargs="+", type=float, default=[0.0, 0.5, 1.0])
    parser.add_argument("--fasts", nargs="+", type=int, default=[8, 16, 32])
    parser.add_argument("--slows", nargs="+", type=int, default=[32, 64, 128])
    parser.add_argument("--ks", nargs="+", type=int, default=[6, 12, 24])
    return parser.parse_args()


def main():
    args = parse_args()
    symbols = args.symbols or sorted(
        s for s in POINTS if (DATA_DIR / f"{s}_{args.timeframe}.csv").exists())
    combos = list(combinations(args))

    fold_rows = []
    summary_rows = []
    for idx, symbol in enumerate(symbols, 1):
        print(f"[{idx}/{len(symbols)}] {symbol}", flush=True)
        df, fx = prepare_candles(symbol, args.timeframe)
        units = args.units if args.units is not None else lot_units(symbol)

        # Daily returns of every grid combo (the expensive part).
        daily = {}
        for params, target_fn in combos:
            eq, stats = run_backtest(df, target_fn(df), units=units, point=POINTS[symbol],
                                     fx=fx, initial_equity=args.equity,
                                     bars_per_year=BARS_PER_YEAR[args.timeframe])
            ret = eq.resample("1D").last().dropna().pct_change(fill_method=None).dropna()
            label = "/".join(f"{v:g}" for v in params.values())
            daily[label] = (ret, stats["blown_up"])

        start, end = df["datetime"].min(), df["datetime"].max()
        train_end = start + (end - start) * args.train_frac
        step = (end - train_end) / args.folds

        oos_parts = []
        train_sharpes, test_sharpes = [], []
        for k in range(args.folds):
            t0 = train_end + step * k
            t1 = t0 + step
            best_label, best_sr = None, float("-inf")
            for label, (ret, blown) in daily.items():
                train = ret[ret.index < t0]
                if blown and ret.index.max() < t0:  # died during training: never pick
                    continue
                sr = sharpe_of(train)
                if sr > best_sr:
                    best_label, best_sr = label, sr
            if best_label is None:
                continue
            ret = daily[best_label][0]
            test = ret[(ret.index >= t0) & (ret.index < t1)]
            if test.empty:
                continue
            oos_parts.append(test)
            test_sr = sharpe_of(test)
            train_sharpes.append(best_sr)
            test_sharpes.append(test_sr)
            fold_rows.append({
                "symbol": symbol, "fold": k + 1,
                "test_start": t0.date(), "test_end": t1.date(),
                "combo": best_label, "train_sharpe": best_sr,
                "test_sharpe": test_sr, "test_return_pct": ((1 + test).prod() - 1) * 100,
            })

        if not oos_parts:
            summary_rows.append({
                "symbol": symbol, "folds": 0, "oos_sharpe": float("nan"),
                "oos_return_pct": float("nan"), "folds_positive": 0,
                "mean_train_sharpe": float("nan"), "mean_test_sharpe": float("nan"),
            })
            continue
        oos = pd.concat(oos_parts)
        summary_rows.append({
            "symbol": symbol,
            "folds": len(oos_parts),
            "oos_sharpe": sharpe_of(oos),
            "oos_return_pct": ((1 + oos).prod() - 1) * 100,
            "folds_positive": sum(r["test_return_pct"] > 0 for r in fold_rows
                                  if r["symbol"] == symbol),
            "mean_train_sharpe": sum(train_sharpes) / len(train_sharpes),
            "mean_test_sharpe": sum(test_sharpes) / len(test_sharpes),
        })

    summary = pd.DataFrame(summary_rows).sort_values("oos_sharpe", ascending=False)
    print(f"{args.strategy} {args.timeframe}: walk-forward, {args.folds} folds, "
          f"train {args.train_frac:.0%} anchored")
    print(summary.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    oos = summary["oos_sharpe"].replace(float("-inf"), float("nan"))
    print(f"\nmean OOS Sharpe {oos.mean():+.2f} | median "
          f"{oos.median():+.2f} | positive "
          f"{(oos > 0).sum()} of {len(summary)} symbols"
          f" | mean OOS return {summary['oos_return_pct'].mean():+.0f}%")

    RESULTS_DIR.mkdir(exist_ok=True)
    folds_path = RESULTS_DIR / f"wfo_{args.strategy}_{args.timeframe}.csv"
    pd.DataFrame(fold_rows).to_csv(folds_path, index=False)
    print(f"saved {folds_path}")


if __name__ == "__main__":
    main()

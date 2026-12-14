"""Evaluate the paper's long/cash SVR against buy-and-hold on MT5 candles."""
import argparse
import json

import numpy as np
import pandas as pd

from backtest import BARS_PER_YEAR, run_backtest
from run_backtest import POINTS, REPORT_DIR, load_candles
from tp_svr import walk_forward


def prepare(df, missing_spread=None):
    """Use native quotes. Never impute old spreads using later observations."""
    df = df.copy()
    dates = df["datetime"]
    if dates.isna().any() or dates.duplicated().any() or not dates.is_monotonic_increasing:
        raise ValueError("expected unique timestamps in increasing order")
    prices = df[["open", "close"]].to_numpy(dtype=float)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        raise ValueError("open and close must be finite and positive")
    spread = df["spread"].astype(float)
    spread = spread.where(np.isfinite(spread) & (spread > 0))
    if missing_spread is None:
        spread = spread.fillna(spread.expanding().median().shift())
    elif not np.isfinite(missing_spread) or missing_spread <= 0:
        raise ValueError("--missing-spread must be positive in MT5 points")
    else:
        spread = spread.fillna(missing_spread)
    df["spread"] = spread
    return df


def evaluate(df, symbol, timeframe, spread_mult=1.0, **options):
    """One continuous out-of-sample account, including every idle bar."""
    if not np.isfinite(spread_mult) or spread_mult < 0:
        raise ValueError("--spread-mult must be finite and non-negative")
    signals, folds = walk_forward(df, **options)
    first = int(folds["test_start"].iloc[0])
    candles = df.iloc[first:]
    if candles["spread"].iloc[1:].isna().any():
        raise ValueError("no prior positive spread for some fills, set --missing-spread")
    for col in ("train_start", "validation_start", "test_start", "test_end"):
        folds[col] = df["datetime"].iloc[folds[col]].to_numpy()
    path = signals.iloc[first:].set_index(pd.DatetimeIndex(candles["datetime"]))
    summary = []
    for name, target in (("tp_svr", path["target"]), ("buy_hold", pd.Series(1, index=path.index))):
        equity, stats = run_backtest(
            candles, target, point=POINTS[symbol], invest_all=True,
            spread_mult=spread_mult, bars_per_year=BARS_PER_YEAR[timeframe],
        )
        path[name] = equity
        held = target.iloc[:-1]  # each decision except the last has a following open
        summary.append(dict(symbol=symbol, timeframe=timeframe, strategy=name,
                            first_open=path.index[1], last_close=path.index[-1],
                            return_pct=stats["return_pct"], sharpe=stats["sharpe"],
                            max_drawdown_pct=stats["max_drawdown_pct"],
                            fills=stats["trades"], round_trips=int((held.diff() < 0).sum()),
                            in_market_pct=100 * held.mean()))
    return pd.DataFrame(summary), folds, path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", choices=sorted(POINTS), default=["EURUSD"])
    parser.add_argument("--timeframe", choices=sorted(BARS_PER_YEAR), default="D1")
    parser.add_argument("--pivot", choices=["degree", "momentum", "impact"], default="degree")
    parser.add_argument("--k", type=int, default=10, help="degree pivot radius")
    parser.add_argument("--move", type=float, default=0.02, help="impact or momentum fraction")
    parser.add_argument("--horizon", type=int, default=6, help="momentum lookahead in bars")
    parser.add_argument("--window", type=int, default=8)
    parser.add_argument("--train", type=int, default=504)
    parser.add_argument("--validation", type=int, default=60)
    parser.add_argument("--test", type=int, default=60)
    parser.add_argument("--prices-only", action="store_true", help="disable Fourier features")
    parser.add_argument("--spread-mult", type=float, default=1.0)
    parser.add_argument("--missing-spread", type=float, help="fallback in MT5 points")
    parser.add_argument("--output", help="run name under reports/")
    args = parser.parse_args()
    if args.output is None:
        args.output = f"tp_svr_{args.pivot}" + ("_prices" if args.prices_only else "")
    if not args.output.replace("-", "").replace("_", "").isalnum():
        parser.error("use letters, digits, underscores or dashes for the run name")

    dest = REPORT_DIR / args.output
    dest.mkdir(parents=True, exist_ok=True)
    for symbol in args.symbols:
        print(f"{symbol} {args.timeframe} {args.pivot}", flush=True)
        try:
            df = prepare(load_candles(symbol, args.timeframe), args.missing_spread)
            summary, folds, path = evaluate(
                df, symbol, args.timeframe, args.spread_mult, train=args.train,
                validation=args.validation, test=args.test, window=args.window,
                pivot=args.pivot, k=args.k, move=args.move, horizon=args.horizon,
                fourier=not args.prices_only,
            )
        except (FileNotFoundError, ValueError) as error:
            parser.error(f"{symbol}: {error}")
        fitted = (folds.status == "ok").sum()
        print(f"{fitted}/{len(folds)} blocks fitted, {len(folds)-fitted} forced to cash")
        print(summary.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
        prefix = dest / f"{symbol}_{args.timeframe}"
        with open(f"{prefix}_config.json", "w", encoding="utf-8") as handle:
            json.dump(vars(args), handle, indent=2)
        summary.to_csv(f"{prefix}_summary.csv", index=False)
        folds.to_csv(f"{prefix}_folds.csv", index=False)
        path.to_csv(f"{prefix}_path.csv")
        print(f"Saved results under {dest}")


if __name__ == "__main__":
    main()

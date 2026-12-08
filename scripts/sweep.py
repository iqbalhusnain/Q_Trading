"""Grid-search a strategy's parameters and rank the results.

Every combination of the given parameter values is backtested on every symbol.
The full results are saved to reports/sweep_<strategy>.csv and a heatmap of the
two chosen parameters is rendered per symbol.

Examples:
    python scripts/sweep.py
    python scripts/sweep.py --symbols EURUSD GBPUSD XAUUSD
    python scripts/sweep.py --strategy momentum --fasts 8 16 32 --slows 32 64 128
    python scripts/sweep.py --metric net_pnl --spread-mult 2
"""
import argparse
from functools import partial
from itertools import product
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from backtest import BARS_PER_YEAR, RESAMPLE_RULES, resample_candles, run_backtest
from run_backtest import DATA_DIR, POINTS, REPORT_DIR
from strategies import mean_reversion_zscore, momentum_ma


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbols", nargs="+", default=["EURUSD"], choices=sorted(POINTS))
    parser.add_argument("--timeframe", default="M15", choices=["M15", "H1", "H4"])
    parser.add_argument("--strategy", default="meanrev", choices=["meanrev", "momentum"])
    parser.add_argument("--windows", nargs="+", type=int, default=[48, 96, 192])
    parser.add_argument("--entries", nargs="+", type=float, default=[1.0, 1.5, 2.0, 2.5, 3.0])
    parser.add_argument("--exits", nargs="+", type=float, default=[0.0, 0.5, 1.0])
    parser.add_argument("--fasts", nargs="+", type=int, default=[8, 16, 32])
    parser.add_argument("--slows", nargs="+", type=int, default=[32, 64, 128])
    parser.add_argument("--metric", default="sharpe",
                        help="stat used for ranking (sharpe, net_pnl, return_pct, ...)")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--spread-mult", type=float, default=1.0,
                        help="stress-test factor applied to the spread")
    parser.add_argument("--units", type=float, default=100000.0,
                        help="position size when the signal is 1 (FX: 100000 = 1 lot, gold: 100 = 1 lot)")
    parser.add_argument("--equity", type=float, default=10000.0, help="starting equity")
    parser.add_argument("--heatmap-x", help="parameter on the heatmap x axis")
    parser.add_argument("--heatmap-y", help="parameter on the heatmap y axis")
    return parser.parse_args()


def combinations(args):
    """Yield (params dict, target function) for every grid point of the chosen strategy."""
    if args.strategy == "meanrev":
        for w, e, x in product(args.windows, args.entries, args.exits):
            yield ({"window": w, "entry": e, "exit": x},
                   partial(mean_reversion_zscore, window=w, entry=e, exit=x))
    else:
        for f, s in product(args.fasts, args.slows):
            yield {"fast": f, "slow": s}, partial(momentum_ma, fast=f, slow=s)


def plot_heatmap(results, symbol, strategy, timeframe, x_param, y_param, metric):
    sub = results[results["symbol"] == symbol]
    if x_param not in sub.columns or y_param not in sub.columns:
        return None
    pivot = sub.pivot_table(index=y_param, columns=x_param, values=metric, aggfunc="mean")
    if pivot.empty:
        print(f"skip heatmap for {symbol}: no finite {metric} values (all runs blew up?)")
        return None

    fig, ax = plt.subplots(figsize=(7, 5))
    im = ax.imshow(pivot.to_numpy(), cmap="RdYlGn", aspect="auto", origin="lower")
    ax.set_xticks(range(len(pivot.columns)), [f"{v:g}" for v in pivot.columns])
    ax.set_yticks(range(len(pivot.index)), [f"{v:g}" for v in pivot.index])
    ax.set_xlabel(x_param)
    ax.set_ylabel(y_param)
    ax.set_title(f"{symbol} {strategy}: mean {metric} (other params averaged)")
    for i in range(pivot.shape[0]):
        for j in range(pivot.shape[1]):
            value = pivot.iat[i, j]
            if pd.notna(value):
                ax.text(j, i, f"{value:.2f}", ha="center", va="center", fontsize=8)
    fig.colorbar(im, ax=ax)
    fig.tight_layout()
    path = REPORT_DIR / f"sweep_{symbol}_{strategy}_{timeframe}_heatmap.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def main():
    args = parse_args()
    combos = list(combinations(args))
    param_cols = list(combos[0][0])
    x_param = args.heatmap_x or param_cols[-2]
    y_param = args.heatmap_y or param_cols[-1]

    rows = []
    for symbol in args.symbols:
        df = pd.read_csv(DATA_DIR / f"{symbol}_M15.csv", parse_dates=["datetime"])
        if args.timeframe != "M15":
            df = resample_candles(df, RESAMPLE_RULES[args.timeframe])
        for params, target_fn in combos:
            _, stats = run_backtest(df, target_fn(df), units=args.units, point=POINTS[symbol],
                                    initial_equity=args.equity, spread_mult=args.spread_mult,
                                    bars_per_year=BARS_PER_YEAR[args.timeframe])
            rows.append({"symbol": symbol, **params, **stats})
        print(f"{symbol}: {len(combos)} combinations done")

    results = pd.DataFrame(rows)
    REPORT_DIR.mkdir(exist_ok=True)
    csv_path = REPORT_DIR / f"sweep_{args.strategy}_{args.timeframe}.csv"
    results.to_csv(csv_path, index=False)

    show = ["symbol", *param_cols, args.metric, "return_pct", "max_drawdown_pct",
            "trades", "costs", "blown_up"]
    print(f"\n=== per-symbol results: top {args.top} by {args.metric} ===")
    top = results.dropna(subset=[args.metric]).sort_values(args.metric, ascending=False)
    print(top[show].head(args.top).to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    if len(args.symbols) > 1:
        agg = (results.groupby(param_cols)[[args.metric, "return_pct"]]
                     .mean()
                     .sort_values(args.metric, ascending=False)
                     .reset_index())
        print(f"\n=== averaged over {len(args.symbols)} symbols: top {args.top} by mean {args.metric} ===")
        print(agg.head(args.top).to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    for symbol in args.symbols:
        path = plot_heatmap(results, symbol, args.strategy, args.timeframe,
                            x_param, y_param, args.metric)
        if path:
            print(f"saved {path}")
    print(f"\nfull results: {csv_path}")


if __name__ == "__main__":
    main()

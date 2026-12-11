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

from backtest import BARS_PER_YEAR, run_backtest
from run_backtest import POINTS, REPORT_DIR, lot_units, prepare_candles
from strategies import (mean_reversion_zscore, meanrev_regime, momentum_ma,
                        momentum_regime, tp_oscillator_strategy)

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbols", nargs="+", default=["EURUSD"], choices=sorted(POINTS))
    parser.add_argument("--timeframe", default="M15", choices=sorted(BARS_PER_YEAR))
    parser.add_argument("--strategy", default="meanrev",
                        choices=["meanrev", "momentum", "meanrev_regime", "momentum_regime",
                                 "tp_oscillator"])
    parser.add_argument("--windows", nargs="+", type=int, default=[48, 96, 192])
    parser.add_argument("--entries", nargs="+", type=float, default=[1.0, 1.5, 2.0, 2.5, 3.0])
    parser.add_argument("--exits", nargs="+", type=float, default=[0.0, 0.5, 1.0])
    parser.add_argument("--fasts", nargs="+", type=int, default=[8, 16, 32])
    parser.add_argument("--slows", nargs="+", type=int, default=[32, 64, 128])
    parser.add_argument("--ks", nargs="+", type=int, default=[6, 12, 24],
                        help="swing half-windows for regime strategies")
    parser.add_argument("--metric", default="sharpe",
                        help="stat used for ranking (sharpe, net_pnl, return_pct, ...)")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--no-plots", action="store_true", help="skip the per-symbol heatmaps")
    parser.add_argument("--spread-mult", type=float, default=1.0,
                        help="stress-test factor applied to the spread")
    parser.add_argument("--units", type=float,
                        help="position size when the signal is 1 (default: one lot per instrument)")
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
    elif args.strategy == "momentum":
        for f, s in product(args.fasts, args.slows):
            yield {"fast": f, "slow": s}, partial(momentum_ma, fast=f, slow=s)
    elif args.strategy == "momentum_regime":
        for f, s, k in product(args.fasts, args.slows, args.ks):
            yield ({"fast": f, "slow": s, "k": k},
                   partial(momentum_regime, fast=f, slow=s, k=k))
    elif args.strategy == "tp_oscillator":
        for w, k, e, x in product(args.windows, args.ks, args.entries, args.exits):
            if e >= x:  # the oscillator entry must sit below its exit
                continue
            yield ({"window": w, "k": k, "entry": e, "exit": x},
                   partial(tp_oscillator_strategy, window=w, k=k, entry=e, exit=x))
    else:
        for w, e, x, k in product(args.windows, args.entries, args.exits, args.ks):
            yield ({"window": w, "entry": e, "exit": x, "k": k},
                   partial(meanrev_regime, window=w, entry=e, exit=x, k=k))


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


def markdown_grid(results, param_cols, metric):
    """Complete grid as a markdown table: one row per symbol, one column per parameter combo."""
    order = results[param_cols].drop_duplicates().sort_values(param_cols)
    labels = order.astype(str).agg("/".join, axis=1).tolist()
    table = results.assign(combo=results[param_cols].astype(str).agg("/".join, axis=1)) \
                   .pivot_table(index="symbol", columns="combo", values=metric, aggfunc="mean")
    table = table.reindex(columns=labels)  # numeric parameter order, not string order

    lines = ["| symbol | " + " | ".join(labels) + " |",
             "|" + "---|" * (len(labels) + 1)]
    for symbol, row in table.iterrows():
        cells = ["-" if pd.isna(v) else f"{v:.2f}" for v in row]
        lines.append(f"| {symbol} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    args = parse_args()
    combos = list(combinations(args))
    param_cols = list(combos[0][0])
    x_param = args.heatmap_x or param_cols[-2]
    y_param = args.heatmap_y or param_cols[-1]

    rows = []
    for symbol in args.symbols:
        df, fx = prepare_candles(symbol, args.timeframe)
        units = args.units if args.units is not None else lot_units(symbol)
        for params, target_fn in combos:
            _, stats = run_backtest(df, target_fn(df), units=units, point=POINTS[symbol],
                                    fx=fx, initial_equity=args.equity,
                                    spread_mult=args.spread_mult,
                                    bars_per_year=BARS_PER_YEAR[args.timeframe])
            rows.append({"symbol": symbol, **params, **stats})
        print(f"{symbol}: {len(combos)} combinations done")

    results = pd.DataFrame(rows)
    RESULTS_DIR.mkdir(exist_ok=True)
    csv_path = RESULTS_DIR / f"sweep_{args.strategy}_{args.timeframe}.csv"
    results.to_csv(csv_path, index=False)

    show = ["symbol", *param_cols, args.metric, "return_pct", "max_drawdown_pct",
            "trades", "costs", "blown_up"]
    # A blown-up account has no meaningful Sharpe: exclude those rows from rankings.
    ranked = results.copy()
    ranked.loc[ranked["blown_up"], args.metric] = float("nan")
    print(f"\n=== per-symbol results: top {args.top} by {args.metric} (blown accounts excluded) ===")
    top = ranked.dropna(subset=[args.metric]).sort_values(args.metric, ascending=False)
    print(top[show].head(args.top).to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    if len(args.symbols) > 1:
        clean = ranked.dropna(subset=[args.metric])
        agg = (clean.groupby(param_cols)[[args.metric, "return_pct"]]
                    .mean()
                    .sort_values(args.metric, ascending=False)
                    .reset_index())
        print(f"\n=== averaged over {len(args.symbols)} symbols: top {args.top} by mean {args.metric} ===")
        print(agg.head(args.top).to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    for symbol in args.symbols if not args.no_plots else []:
        path = plot_heatmap(results, symbol, args.strategy, args.timeframe,
                            x_param, y_param, args.metric)
        if path:
            print(f"saved {path}")

    grid_path = RESULTS_DIR / f"grid_{args.strategy}_{args.timeframe}.md"
    grid_path.write_text(markdown_grid(results, param_cols, args.metric), encoding="utf-8")
    print(f"grid table: {grid_path}")
    print(f"full results: {csv_path}")


if __name__ == "__main__":
    main()

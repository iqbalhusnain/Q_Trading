"""Pairs trading: cointegration scan + spread mean-reversion backtests.

Scan: for every pair of instruments, regress log(y) on log(x) (hedge ratio
beta), test the residual spread for stationarity (ADF, Engle-Granger style)
and estimate its mean-reversion half-life. Pairs are ranked by ADF p-value;
near-mechanical pairs (|corr| above --max-corr) and slow spreads (half-life
above --max-half-life bars) are dropped.

Backtest: trade the top pairs (each instrument used at most once) with a
rolling z-score of the log spread - long the spread when it is stretched
below, short when above. P&L is notional * change in log spread, so every
instrument gives a comparable USD number; costs charge the relative spread
of both legs on the traded notional.

Usage:
    python scripts/pairs.py --timeframe D1
    python scripts/pairs.py --timeframe H4 --top 5 --entry 2.5
"""
import argparse
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import adfuller

from backtest import BARS_PER_YEAR, performance_stats
from run_backtest import DATA_DIR, POINTS

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"


def load_frame(symbol, timeframe):
    """Raw close and relative spread (spread / price), indexed by datetime.

    Raw quote-currency prices on purpose: with P&L normalized by USD notional
    the currency conversion cancels, and it avoids the degenerate USD-base
    marking of the single-instrument engine (USDCAD/USDCHF/USDJPY convert to a
    constant 1.0 USD price, because one unit of the base is always worth 1 USD).
    """
    df = pd.read_csv(DATA_DIR / f"{symbol}_{timeframe}.csv", parse_dates=["datetime"])
    df = df.set_index("datetime")
    df["rel_spread"] = df["spread"] * POINTS[symbol] / df["close"]
    return df[["close", "rel_spread"]]


def scan_pairs(frames, min_bars=500, max_corr=0.995, max_half_life=250,
               start=None, end=None):
    rows = []
    for a, b in combinations(sorted(frames), 2):
        joined = pd.concat({"y": frames[a]["close"], "x": frames[b]["close"]},
                           axis=1).dropna()
        if start is not None:
            joined = joined[joined.index >= start]
        if end is not None:
            joined = joined[joined.index < end]
        if len(joined) < min_bars:
            continue
        ly, lx = np.log(joined["y"].to_numpy()), np.log(joined["x"].to_numpy())
        corr = np.corrcoef(ly, lx)[0, 1]
        # near-perfect correlation = two pairs sharing a currency; the spread is
        # mechanically stationary and the trade is just the cross, with extra costs
        if not np.isfinite(corr) or abs(corr) > max_corr:
            continue
        lx0 = lx - lx.mean()  # centering keeps polyfit well conditioned
        beta = np.polyfit(lx0, ly, 1)[0]
        alpha = ly.mean() - beta * lx.mean()
        spread = ly - (alpha + beta * lx)
        try:
            p_value = adfuller(spread, autolag="AIC")[1]
        except Exception:
            continue
        # half-life of mean reversion from an AR(1) on the spread
        phi = np.polyfit(spread[:-1] - spread[:-1].mean(), np.diff(spread), 1)[0]
        half_life = -np.log(2) / np.log(1 + phi) if -1 < phi < 0 else np.inf
        if not np.isfinite(half_life) or half_life > max_half_life:
            continue
        rows.append({"pair": f"{a}/{b}", "y": a, "x": b, "beta": beta,
                     "adf_p": p_value, "half_life": half_life,
                     "corr": corr, "bars": len(joined)})
    return pd.DataFrame(rows).sort_values("adf_p")


def backtest_pair(frames, row, timeframe, entry=2.0, exit=0.5, window=60,
                  notional=10000.0, initial_equity=10000.0, start=None, end=None):
    """Trade the log spread y - beta*x on a rolling z-score; costs on both legs."""
    beta = row["beta"]
    joined = pd.concat({"y": frames[row["y"]]["close"], "x": frames[row["x"]]["close"],
                        "ry": frames[row["y"]]["rel_spread"],
                        "rx": frames[row["x"]]["rel_spread"]},
                       axis=1).dropna()
    if start is not None:
        joined = joined[joined.index >= start]
    if end is not None:
        joined = joined[joined.index < end]
    raw = np.log(joined["y"]) - beta * np.log(joined["x"])
    spread = raw.to_numpy()
    z = ((raw - raw.rolling(window).mean()) / raw.rolling(window).std()).to_numpy()
    # cost of trading one notional unit: relative spread of the y leg plus the
    # (hedge-ratio scaled) x leg
    cost_unit = (joined["ry"] + abs(beta) * joined["rx"]).to_numpy()

    desired = np.zeros(len(joined))
    state = 0
    for i in range(len(joined)):
        zi = z[i]
        if not np.isnan(zi):
            if state == 0:
                if zi > entry:
                    state = -1
                elif zi < -entry:
                    state = 1
            elif state == 1 and zi > -exit:
                state = 0
            elif state == -1 and zi < exit:
                state = 0
        desired[i] = state

    n = len(joined)
    equity = np.empty(n)
    equity[0] = initial_equity
    cash = initial_equity
    pos = 0.0
    trades = 0
    costs = 0.0
    bars_in_market = 0
    blown = False
    for i in range(1, n):
        cash += pos * (spread[i] - spread[i - 1])
        want = desired[i - 1] * notional  # decided at the previous close
        if want != pos:
            trade = want - pos
            fee = abs(trade) * cost_unit[i]
            cash -= fee
            costs += fee
            pos = want
            trades += 1
        if pos != 0:
            bars_in_market += 1
        if not blown and cash <= 0:
            blown = True
            desired[i:] = 0.0
            cash, pos = 0.0, 0.0
        equity[i] = cash

    eq = pd.Series(equity, index=joined.index, name="equity")
    stats = performance_stats(eq, pd.Series(spread, index=joined.index), initial_equity,
                              trades, costs, bars_in_market, notional, blown,
                              BARS_PER_YEAR[timeframe])
    return eq, stats


def pick_pairs(scan, top):
    """Best pairs, each instrument used at most once."""
    picks = []
    used = set()
    for _, row in scan.iterrows():
        if len(picks) >= top:
            break
        if row["y"] in used or row["x"] in used:
            continue
        picks.append(row)
        used.update((row["y"], row["x"]))
    return picks


def run_walkforward(frames, args):
    """Re-select pairs on the past, trade the future; one anchored train split."""
    start = min(f.index.min() for f in frames.values())
    end = max(f.index.max() for f in frames.values())
    train_end = start + (end - start) * args.wf_train
    step = (end - train_end) / args.wf_folds
    print(f"\n=== pairs walk-forward: train {start.date()}..{train_end.date()}, "
          f"{args.wf_folds} anchored test folds, re-selected each fold ===")
    fold_rows = []
    for k in range(args.wf_folds):
        t0 = train_end + step * k
        t1 = t0 + step
        scan = scan_pairs(frames, min_bars=args.min_bars, max_corr=args.max_corr,
                          max_half_life=args.max_half_life, start=start, end=t0)
        picks = pick_pairs(scan, args.top)
        sharpes = []
        for row in picks:
            _, stats = backtest_pair(frames, row, args.timeframe, entry=args.entry,
                                     exit=args.exit, window=args.window,
                                     notional=args.notional, initial_equity=args.equity,
                                     start=t0, end=t1)
            sharpes.append(stats["sharpe"])
            fold_rows.append({"fold": k + 1, "test_start": t0.date(),
                              "test_end": t1.date(), "pair": row["pair"],
                              "adf_p": row["adf_p"], "half_life": row["half_life"],
                              "sharpe": stats["sharpe"],
                              "return_pct": stats["return_pct"],
                              "trades": stats["trades"],
                              "blown_up": stats["blown_up"]})
        s = pd.Series(sharpes, dtype=float).dropna()
        if len(s):
            print(f"fold {k + 1} [{t0.date()}..{t1.date()}]: {len(picks)} pairs | "
                  f"mean SR {s.mean():+.2f} | median {s.median():+.2f} | "
                  f"positive {(s > 0).sum()}/{len(s)}")
        else:
            print(f"fold {k + 1} [{t0.date()}..{t1.date()}]: no pairs passed the filters")

    wf = pd.DataFrame(fold_rows)
    if wf.empty:
        print("\nno walk-forward folds produced any trades")
        return
    print("\nper-pair detail:")
    print(wf.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    s = wf["sharpe"].dropna()
    print(f"\nall folds: mean SR {s.mean():+.2f} | median {s.median():+.2f} | "
          f"positive {(s > 0).sum()} of {len(s)}")
    path = RESULTS_DIR / f"pairs_wf_{args.timeframe}.csv"
    wf.to_csv(path, index=False)
    print(f"saved {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeframe", default="D1", choices=sorted(BARS_PER_YEAR))
    parser.add_argument("--symbols", nargs="+", choices=sorted(POINTS))
    parser.add_argument("--top", type=int, default=10, help="pairs to backtest")
    parser.add_argument("--min-bars", type=int, default=500)
    parser.add_argument("--max-corr", type=float, default=0.995,
                        help="skip pairs whose legs correlate above this (mechanical spreads)")
    parser.add_argument("--max-half-life", type=float, default=250,
                        help="skip spreads that revert slower than this many bars")
    parser.add_argument("--window", type=int, default=60, help="z-score window in bars")
    parser.add_argument("--entry", type=float, default=2.0)
    parser.add_argument("--exit", type=float, default=0.5)
    parser.add_argument("--notional", type=float, default=10000.0,
                        help="USD notional per spread unit")
    parser.add_argument("--equity", type=float, default=10000.0)
    parser.add_argument("--walkforward", action="store_true",
                        help="re-select pairs on the past and trade the future "
                             "instead of the in-sample backtests")
    parser.add_argument("--wf-folds", type=int, default=3, help="test folds")
    parser.add_argument("--wf-train", type=float, default=0.5,
                        help="share of history reserved for the first training window")
    args = parser.parse_args()

    symbols = args.symbols or sorted(POINTS)
    print(f"loading {len(symbols)} symbols on {args.timeframe} ...")
    frames = {s: load_frame(s, args.timeframe) for s in symbols}

    if args.walkforward:
        run_walkforward(frames, args)
        return

    scan = scan_pairs(frames, min_bars=args.min_bars, max_corr=args.max_corr,
                      max_half_life=args.max_half_life)
    print(f"\n=== cointegration scan: {len(scan)} pairs pass the filters "
          f"(lower adf_p = more stationary spread) ===")
    print(scan.head(args.top).to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    # each instrument may appear in at most one tested pair
    picks = pick_pairs(scan, args.top)

    rows = []
    for row in picks:
        _, stats = backtest_pair(frames, row, args.timeframe, entry=args.entry,
                                 exit=args.exit, window=args.window,
                                 notional=args.notional, initial_equity=args.equity)
        rows.append({"pair": row["pair"], "adf_p": row["adf_p"],
                     "half_life": row["half_life"], "sharpe": stats["sharpe"],
                     "return_pct": stats["return_pct"],
                     "max_drawdown_pct": stats["max_drawdown_pct"],
                     "trades": stats["trades"], "costs": stats["costs"],
                     "blown_up": stats["blown_up"]})
    bt = pd.DataFrame(rows).sort_values("sharpe", ascending=False)
    print(f"\n=== in-sample spread MR backtests (z {args.entry}/{args.exit}, "
          f"window {args.window}, {args.notional:,.0f} USD per unit) ===")
    print(bt.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    pos = (bt["sharpe"] > 0).sum()
    print(f"\npositive Sharpe: {pos} of {len(bt)} pairs | median {bt['sharpe'].median():.2f}")

    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"pairs_scan_{args.timeframe}.csv"
    scan.to_csv(path, index=False)
    print(f"saved {path}")


if __name__ == "__main__":
    main()

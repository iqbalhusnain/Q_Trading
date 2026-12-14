"""Replication of the SVR turning-point model of El-Yaniv & Faynburd on MT5 data.

Paper: "Autoregressive short-term prediction of turning points using support
vector regression", arXiv:1209.0127.

Protocol (paper Sections 5, 6 and 9): rolling train/validation/test segments
(504/60/60 bars by default). On every task an epsilon-SVR (RBF kernel) is trained
on the train segment to regress the TP oscillator, its C/gamma/epsilon are
selected over the paper's grid by the TpRMSE loss on the validation segment, the
T_low/T_high decision thresholds are optimized on the same segment, and the
model then trades the unseen test segment (long/cash, plus a long/short variant).

Models compared under identical conditions: ridge regression (our existing
approach in this pipeline), SVR on prices only, on Fourier features only, on
both, and buy & hold.

Prices are raw quote-currency prices: Sharpe ratios and percentage returns are
per-instrument scale-free quantities and this avoids the degenerate USD-base
marking documented in RESULTS.md. Trades are all-in (the paper's rule) and pay
the recorded spread.

Usage:
    python scripts/tp_svr.py --symbols EURUSD
    python scripts/tp_svr.py
    python scripts/tp_svr.py --pivot impact --gamma 0.02 --tasks 40
"""
import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import wilcoxon
from sklearn.svm import SVR

from run_backtest import DATA_DIR, POINTS
from tp_oscillator import (PIVOT_FUNCTIONS, alternating, confirmation_horizon,
                           pivot_args, tp_oscillator)

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
TRADING_DAYS = 252

# The paper's grid (Section 9.5). sklearn's gamma is 1 / sigma^2 of the paper's
# kernel K(x, x') = exp(-||x - x'||^2 / sigma^2).
SVR_GRID = {"C": [0.1, 1.0, 100.0], "gamma": [100.0, 1.0, 1e-4],
            "epsilon": [0.01, 0.05, 0.1]}

MODEL_FEATURES = {"ridge": "both", "svr_prices": "prices",
                  "svr_fourier": "fourier", "svr_both": "both"}
MODEL_ORDER = ["ridge", "svr_prices", "svr_fourier", "svr_both", "bah"]


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--symbols", nargs="+", default=["EURUSD"], choices=sorted(POINTS))
    parser.add_argument("--timeframe", default="D1", choices=["M15", "H1", "H4", "D1"])
    parser.add_argument("--window", type=int, default=8, help="backward window length")
    parser.add_argument("--pivot", default="degree", choices=sorted(PIVOT_FUNCTIONS))
    parser.add_argument("--k", type=int, default=10, help="pivot degree")
    parser.add_argument("--gamma", type=float, default=0.02,
                        help="swing size for momentum/impact pivots")
    parser.add_argument("--lookahead", type=int, default=6,
                        help="lookahead window for momentum pivots")
    parser.add_argument("--impact-guard", type=int, default=250,
                        help="guard bars before the label cutoff for impact pivots")
    parser.add_argument("--n-train", type=int, default=504)
    parser.add_argument("--n-valid", type=int, default=60)
    parser.add_argument("--n-test", type=int, default=60)
    parser.add_argument("--tasks", type=int, default=50,
                        help="prediction tasks per symbol (spread over the history)")
    parser.add_argument("--sides", default="both", choices=["long-cash", "long-short", "both"])
    parser.add_argument("--ridge-alpha", type=float, default=1e-3)
    parser.add_argument("--jobs", type=int, default=1,
                        help="parallel worker processes (symbols are independent)")
    parser.add_argument("--out", help="CSV path (default results/tp_svr_<tf>.csv)")
    return parser.parse_args()


def load_symbol(symbol, timeframe):
    """Open, close and spread (in price units) of one instrument."""
    df = pd.read_csv(DATA_DIR / f"{symbol}_{timeframe}.csv", parse_dates=["datetime"])
    spread = df["spread"].to_numpy(dtype=float) * POINTS[symbol]
    zero = spread <= 0  # missing in old broker history: floor at the median
    if zero.any():
        spread[zero] = np.median(spread)
    return df["open"].to_numpy(dtype=float), df["close"].to_numpy(dtype=float), spread


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------

def features(close, window, kind):
    """Backward-window features for every bar.

    kind: prices | fourier | both. Prices are the window min-max normalized to
    [0, 1] (the paper's normalization); Fourier features are the DFT amplitude
    (divided by the window length) and phase of the normalized window.
    Rows before the first full window repeat row 0; they are never used.
    """
    win = sliding_window_view(np.asarray(close, dtype=float), window)
    lo, hi = win.min(1), win.max(1)
    rng = hi - lo
    norm = np.where(rng[:, None] > 0,
                    (win - lo[:, None]) / np.where(rng > 0, rng, 1)[:, None], 0.0)
    parts = []
    if kind in ("prices", "both"):
        parts.append(norm)
    if kind in ("fourier", "both"):
        spec = np.fft.rfft(norm, axis=1)
        parts.append(np.abs(spec) / window)
        parts.append(np.angle(spec[:, 1:]))
    X = np.hstack(parts)
    return np.vstack([np.repeat(X[:1], window - 1, axis=0), X])


# ---------------------------------------------------------------------------
# Labels (TP oscillator), finalized at the cutoff
# ---------------------------------------------------------------------------

def labels_at(close, cutoff, pivot, extra, guard=None):
    """TP oscillator labels that are final using only data before ``cutoff``.

    Pivots are computed on the past data only and dropped until settled. A bar's
    label is kept only when the next bracketing pivot is at least a confirmation
    horizon older than the cutoff, so no future bar can change it: for degree
    and momentum pivots the horizon is exact (new pivots can only appear within
    the last k / w bars); impact pivots cross at an unbounded time, so they use
    ``guard`` bars as a documented approximation.
    """
    past = close[:cutoff]
    piv = PIVOT_FUNCTIONS[pivot](past, **extra)
    piv = piv.subset(piv.settled_at < cutoff)
    alt = alternating(piv)
    gamma = tp_oscillator(past, alt)
    horizon = confirmation_horizon(pivot, extra)
    if horizon is None:
        horizon = guard if guard is not None else 250
    if len(alt):
        last_final = np.searchsorted(alt.times, cutoff - horizon, side="left") - 1
        if last_final < 0:
            gamma[:] = np.nan
        else:
            gamma[alt.times[last_final]:] = np.nan
    return gamma


# ---------------------------------------------------------------------------
# Loss, model selection
# ---------------------------------------------------------------------------

def tp_reference(gamma_true, gamma_hat, t_low, t_high):
    """The paper's trimmed reference values Gamma'(t) (Section 5.1)."""
    gt = np.asarray(gamma_true, dtype=float)
    gh = np.asarray(gamma_hat, dtype=float)
    ref = gh.copy()
    done = np.zeros(len(gh), dtype=bool)
    cases = [
        ((gt == 1) & (gh < t_high), t_high),      # high false negative
        ((gt != 1) & (gh > t_high), t_high),      # high false positive
        ((gt == 0) & (gh > t_low), t_low),        # low false negative
        ((gt != 0) & (gh < t_low), t_low),        # low false positive
    ]
    for mask, value in cases:
        take = mask & ~done
        ref[take] = value
        done |= take
    return ref


def tp_rmse(gamma_true, gamma_hat, t_low, t_high):
    ref = tp_reference(gamma_true, gamma_hat, t_low, t_high)
    return float(np.sqrt(np.mean((ref - gamma_hat) ** 2)))


def best_thresholds(gamma_true, gamma_hat, step=0.01):
    """Exact grid minimization of TpRMSE over T_low < T_high (Section 5.1, eq. 2)."""
    grid = np.round(np.arange(0.0, 1.0 + 1e-9, step), 2)
    TL, TH = np.meshgrid(grid, grid, indexing="ij")
    err = np.zeros_like(TL)
    used = 0
    for gt, gh in zip(gamma_true, gamma_hat):
        if np.isnan(gt) or np.isnan(gh):
            continue
        used += 1
        if gt == 1:
            m = TH > gh
            err[m] += (TH[m] - gh) ** 2
        elif gt == 0:
            m2 = TH < gh
            m3 = (TL < gh) & ~m2
            err[m2] += (TH[m2] - gh) ** 2
            err[m3] += (TL[m3] - gh) ** 2
        else:
            m2 = TH < gh
            m4 = (TL > gh) & ~m2
            err[m2] += (TH[m2] - gh) ** 2
            err[m4] += (TL[m4] - gh) ** 2
    err[TL >= TH] = np.inf
    j = np.unravel_index(np.argmin(err), err.shape)
    score = math.sqrt(err[j] / used) if used else float("nan")
    return float(TL[j]), float(TH[j]), score


def fit_select(model, Xtr, ytr, Xva, yva, ridge_alpha):
    """Fit one model and select its hyper-parameters/thresholds by validation TpRMSE."""
    if model == "ridge":
        d = Xtr.shape[1]
        w = np.linalg.solve(Xtr.T @ Xtr + ridge_alpha * np.eye(d), Xtr.T @ ytr)
        pred_va = Xva @ w
        t_low, t_high, score = best_thresholds(yva, pred_va)
        return {"predict": lambda X: X @ w, "t_low": t_low, "t_high": t_high,
                "score": score, "params": {"alpha": ridge_alpha}}

    best = None
    for C in SVR_GRID["C"]:
        for gamma in SVR_GRID["gamma"]:
            for eps in SVR_GRID["epsilon"]:
                svr = SVR(kernel="rbf", C=C, gamma=gamma, epsilon=eps).fit(Xtr, ytr)
                pred_va = svr.predict(Xva)
                t_low, t_high, score = best_thresholds(yva, pred_va)
                if best is None or score < best["score"]:
                    best = {"predict": svr.predict, "t_low": t_low, "t_high": t_high,
                            "score": score,
                            "params": {"C": C, "gamma": gamma, "epsilon": eps}}
    return best


# ---------------------------------------------------------------------------
# Trading (paper Section 6) and metrics
# ---------------------------------------------------------------------------

def simulate(open_, close, spread, pred, t_low, t_high, side):
    """All-in trading on one test segment; signals at close t execute at open t+1.

    long-cash (the paper's rule): buy when pred < t_low and flat, sell when
    pred > t_high and long. long-short: additionally opens a short when the
    sell signal fires while long, and flips back to long on a buy signal while
    short.
    """
    n = len(pred)
    wealth = 1.0
    pos = 0
    units = 0.0
    entry = 0.0
    trade_start = 1.0
    curve = np.empty(n)
    trades = []
    blown = False

    for i in range(n):
        sig = pred[i - 1] if i > 0 else np.nan
        if not blown and not np.isnan(sig):
            if pos == 0 and sig < t_low:
                price = open_[i] + spread[i]
                units, entry, pos, trade_start = wealth / price, price, 1, wealth
            elif pos == 1 and sig > t_high:
                wealth += units * (open_[i] - entry)
                trades.append(wealth / trade_start - 1)
                pos, units = 0, 0.0
                if side == "long-short":
                    units, entry, pos, trade_start = wealth / open_[i], open_[i], -1, wealth
            elif pos == -1 and sig < t_low:
                price = open_[i] + spread[i]
                wealth += units * (entry - price)
                trades.append(wealth / trade_start - 1)
                pos, units = 0, 0.0
                if side == "long-short":
                    units, entry, pos, trade_start = wealth / price, price, 1, wealth
        if pos == 1:
            curve[i] = wealth + units * (close[i] - entry)
        elif pos == -1:
            curve[i] = wealth + units * (entry - close[i])
        else:
            curve[i] = wealth
        if not blown and curve[i] <= 0:
            blown, wealth, pos, units = True, 0.0, 0, 0.0
            curve[i] = 0.0
    return curve, trades


def daily_returns(curve):
    prev = curve[:-1]
    return np.diff(curve) / np.where(prev > 0, prev, np.nan)


def segment_metrics(curve, trades):
    ret = curve[-1] - 1.0
    daily = daily_returns(curve)
    daily = daily[np.isfinite(daily)]
    sd = daily.std(ddof=1) if len(daily) > 2 else 0.0
    sharpe = daily.mean() / sd * math.sqrt(TRADING_DAYS) if sd > 0 else np.nan
    mdd = float(np.min(curve / np.maximum.accumulate(curve) - 1)) if np.all(curve > 0) else -1.0
    success = float(np.mean([t > 0 for t in trades])) if trades else np.nan
    return {"ret": ret, "sharpe": sharpe, "mdd": mdd, "trades": len(trades),
            "success": success}


def buy_and_hold(open_, close, spread):
    curve = close / (open_[0] + spread[0])
    return curve, [curve[-1] - 1]


# ---------------------------------------------------------------------------
# One prediction task
# ---------------------------------------------------------------------------

def run_task(o, c, s, start, args, extra, sides):
    tr = slice(start, start + args.n_train)
    va = slice(start + args.n_train, start + args.n_train + args.n_valid)
    te = slice(start + args.n_train + args.n_valid,
               start + args.n_train + args.n_valid + args.n_test)
    labels = labels_at(c, te.start, args.pivot, extra, args.impact_guard)
    feats = {kind: features(c, args.window, kind) for kind in ("prices", "fourier", "both")}

    rows = []
    for model, fkind in MODEL_FEATURES.items():
        X = feats[fkind]
        m_tr = ~np.isnan(labels[tr])
        m_va = ~np.isnan(labels[va])
        if m_tr.sum() < 50 or m_va.sum() < 5:
            continue
        sel = fit_select(model, X[tr][m_tr], labels[tr][m_tr],
                         X[va][m_va], labels[va][m_va], args.ridge_alpha)
        pred = sel["predict"](X[te])
        for side in sides:
            curve, trades = simulate(o[te], c[te], s[te], pred, sel["t_low"],
                                     sel["t_high"], side)
            rows.append({"model": model, "side": side, **segment_metrics(curve, trades),
                         "daily": daily_returns(curve),
                         **{f"p_{key}": value for key, value in sel["params"].items()},
                         "t_low": sel["t_low"], "t_high": sel["t_high"]})

    curve, trades = buy_and_hold(o[te], c[te], s[te])
    for side in sides:
        rows.append({"model": "bah", "side": side, **segment_metrics(curve, trades),
                     "daily": daily_returns(curve)})
    return rows


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def task_starts(n, args):
    """Evenly spread task starts; a task needs train + valid + test bars ahead."""
    last = n - (args.n_train + args.n_valid + args.n_test) - 1
    if last <= 0:
        return []
    return sorted(set(np.linspace(0, last, args.tasks).astype(int).tolist()))


def summarize(task_df):
    """Per symbol/model/side aggregates plus the cross-symbol comparison and tests."""
    per = []
    for (symbol, model, side), group in task_df.groupby(["symbol", "model", "side"]):
        stitched = np.concatenate([d for d in group["daily"] if d is not None])
        stitched = stitched[np.isfinite(stitched)]
        sd = stitched.std(ddof=1) if len(stitched) > 2 else 0.0
        sharpe = stitched.mean() / sd * math.sqrt(TRADING_DAYS) if sd > 0 else np.nan
        per.append({"symbol": symbol, "model": model, "side": side,
                    "tasks": len(group),
                    "mean_task_ret_pct": group["ret"].mean() * 100,
                    "mean_task_sharpe": group["sharpe"].mean(),
                    "oos_sharpe": sharpe,
                    "worst_mdd_pct": group["mdd"].min() * 100,
                    "trades": int(group["trades"].sum()),
                    "mean_success": group["success"].mean(),
                    "positive_tasks_pct": (group["ret"] > 0).mean() * 100})
    per = pd.DataFrame(per)

    cross = []
    for (model, side), group in per.groupby(["model", "side"]):
        cross.append({"model": model, "side": side, "symbols": len(group),
                      "mean_oos_sharpe": group["oos_sharpe"].mean(),
                      "median_oos_sharpe": group["oos_sharpe"].median(),
                      "mean_task_sharpe": group["mean_task_sharpe"].mean(),
                      "mean_task_ret_pct": group["mean_task_ret_pct"].mean(),
                      "symbols_positive_pct": (group["mean_task_ret_pct"] > 0).mean() * 100,
                      "trades": int(group["trades"].sum())})
    cross = pd.DataFrame(cross).sort_values(["side", "mean_oos_sharpe"], ascending=[True, False])

    tests = []
    for side in sorted(per["side"].unique()):
        wide = per[per["side"] == side].pivot(index="symbol", columns="model",
                                             values="oos_sharpe")
        for a, b in [("svr_both", "ridge"), ("svr_both", "svr_prices"),
                     ("svr_both", "svr_fourier"), ("svr_both", "bah"),
                     ("ridge", "bah"), ("svr_prices", "bah"), ("svr_fourier", "bah")]:
            if a not in wide or b not in wide:
                continue
            pair = wide[[a, b]].dropna()
            if len(pair) < 6 or np.allclose(pair[a], pair[b]):
                p = float("nan")
            else:
                p = wilcoxon(pair[a], pair[b]).pvalue
            tests.append({"side": side, "a": a, "b": b, "symbols": len(pair),
                          "median_diff": (pair[a] - pair[b]).median(), "p_value": p})
    return per, cross, pd.DataFrame(tests)


def run_symbol(symbol, args):
    """All prediction tasks of one symbol (top-level so workers can spawn it)."""
    extra = pivot_args(args.pivot, args)
    sides = ["long-cash", "long-short"] if args.sides == "both" else [args.sides]
    o, c, s = load_symbol(symbol, args.timeframe)
    starts = task_starts(len(c), args)
    if not starts:
        print(f"{symbol}: history too short ({len(c)} bars) - skipped", flush=True)
        return pd.DataFrame()
    rows = []
    for start in starts:
        for row in run_task(o, c, s, start, args, extra, sides):
            rows.append({"symbol": symbol, "task_start": start, **row})
    print(f"{symbol}: {len(starts)} tasks done", flush=True)
    return pd.DataFrame(rows)


def main():
    args = parse_args()
    if args.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            frames = list(pool.map(run_symbol, args.symbols, [args] * len(args.symbols)))
    else:
        frames = [run_symbol(symbol, args) for symbol in args.symbols]

    frames = [f for f in frames if not f.empty]
    if not frames:
        print("nothing to do")
        return
    task_df = pd.concat(frames, ignore_index=True)
    per, cross, tests = summarize(task_df)

    RESULTS_DIR.mkdir(exist_ok=True)
    out = Path(args.out) if args.out else RESULTS_DIR / f"tp_svr_replication_{args.timeframe}.csv"
    per.to_csv(out, index=False)
    tasks_out = out.with_name(out.stem + "_tasks.csv")
    task_df.drop(columns=["daily"]).to_csv(tasks_out, index=False)

    fmt = lambda v: f"{v:+.2f}" if pd.notna(v) else "  - "
    for side in sorted(cross["side"].unique()):
        print(f"\n=== {side}: out-of-sample comparison ({len(args.symbols)} symbols) ===")
        sub = cross[cross["side"] == side].set_index("model").reindex(
            [m for m in MODEL_ORDER if m in set(cross["model"])])
        print(f"{'model':12} {'mean SR':>8} {'med SR':>8} {'task SR':>8} "
              f"{'task ret%':>10} {'sym +%':>7} {'trades':>7}")
        for model, row in sub.iterrows():
            print(f"{model:12} {fmt(row['mean_oos_sharpe']):>8} "
                  f"{fmt(row['median_oos_sharpe']):>8} {fmt(row['mean_task_sharpe']):>8} "
                  f"{fmt(row['mean_task_ret_pct']):>10} {row['symbols_positive_pct']:>6.0f}% "
                  f"{int(row['trades']):>7}")

    print("\n=== paired Wilcoxon signed-rank tests over symbols (OOS Sharpe) ===")
    print(tests.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nper-symbol summary: {out}")
    print(f"per-task results:   {tasks_out}")


if __name__ == "__main__":
    main()

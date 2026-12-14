"""Corrected replication of the SVR turning-point model (El-Yaniv & Faynburd).

Paper: "Autoregressive short-term prediction of turning points using support
vector regression", arXiv:1209.0127.

Corrections over the first version (all verified against the saved results):
  * trade accounting keeps entries, exits, completed trades, the open position
    and realized/unrealized P&L separate - a window can no longer report zero
    trades with nonzero P&L;
  * labels are built with a separate cutoff per segment: training labels only
    use data before validation starts, validation labels only data before the
    test window starts (pivot revisions caused by later data cannot leak in);
  * features at bar t use closes t-window .. t-1 only (the paper's
    W_t = X_{t-1}^{t-m}); close[t] is no longer part of the feature;
  * continuous non-overlapping rolling test windows of 60 bars (advance 60),
    with 504 training and 60 validation bars; positions and equity carry across
    windows and idle periods count as zero returns;
  * all models and buy & hold are evaluated over identical dates;
  * missing spreads are imputed with an expanding median of *past* spreads;
  * no fixed confirmation guard: each label is computed only from data before
    its own cutoff, which is causal by construction for every pivot type;
  * the long/short adaptation is symmetric: a short can be opened from cash,
    and flips pay exactly one spread on the new leg.

Models compared under identical conditions: ridge regression (our existing
approach), SVR on prices only, on Fourier features only, on both, a simple
rolling z-score mean reversion and buy & hold.

Prices are raw quote-currency prices (Sharpe and % returns are scale-free);
trades are all-in (the paper's rule) and pay the recorded spread.

Usage:
    python scripts/tp_svr_replication.py --symbols EURUSD
    python scripts/tp_svr_replication.py --max-windows 40   # quick check
    python scripts/tp_svr_replication.py                    # all 28 symbols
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
from tp_oscillator import PIVOT_FUNCTIONS, alternating, pivot_args, tp_oscillator

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
REPORTS_DIR = Path(__file__).resolve().parents[1] / "reports"
TRADING_DAYS = 252

# The paper's grid (Section 9.5). sklearn's gamma is 1 / sigma^2 of the paper's
# kernel K(x, x') = exp(-||x - x'||^2 / sigma^2).
SVR_GRID = {"C": [0.1, 1.0, 100.0], "gamma": [100.0, 1.0, 1e-4],
            "epsilon": [0.01, 0.05, 0.1]}

MODEL_FEATURES = {"ridge": "both", "svr_prices": "prices",
                  "svr_fourier": "fourier", "svr_both": "both"}
MODEL_ORDER = ["ridge", "svr_prices", "svr_fourier", "svr_both", "meanrev", "bah"]
MEANREV_WINDOW, MEANREV_ENTRY, MEANREV_EXIT = 96, 2.0, 0.5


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
    parser.add_argument("--n-train", type=int, default=504)
    parser.add_argument("--n-valid", type=int, default=60)
    parser.add_argument("--n-test", type=int, default=60, help="test window and step")
    parser.add_argument("--max-windows", type=int, default=None,
                        help="limit the rolling windows (quick checks; default: all)")
    parser.add_argument("--ridge-alpha", type=float, default=1e-3)
    parser.add_argument("--jobs", type=int, default=1,
                        help="parallel worker processes (symbols are independent)")
    parser.add_argument("--save-preds", action="store_true",
                        help="save every out-of-sample prediction to reports/tp_svr_preds/")
    parser.add_argument("--resim", action="store_true",
                        help="rebuild the trading table from saved predictions (no refitting)")
    parser.add_argument("--out", help="CSV path (default results/tp_svr_replication_<tf>.csv)")
    return parser.parse_args()


def causal_spread(raw):
    """Keep recorded spreads; fill missing/invalid ones with the past-only median."""
    seen = pd.Series(np.where(raw > 0, raw, np.nan))
    med = seen.expanding(min_periods=1).median().to_numpy()
    out = np.where(raw > 0, raw, med)
    return np.where(np.isnan(out), 0.0, out)  # nothing observed yet


def load_symbol(symbol, timeframe):
    """Open, close and spread (price units).

    Missing spreads (zero in old broker history) are replaced by the median of
    the *past* nonzero spreads only - never by a value computed from future
    observations - and recorded spreads are kept untouched.
    """
    df = pd.read_csv(DATA_DIR / f"{symbol}_{timeframe}.csv", parse_dates=["datetime"])
    raw = df["spread"].to_numpy(dtype=float) * POINTS[symbol]
    return (df["open"].to_numpy(dtype=float), df["close"].to_numpy(dtype=float),
            causal_spread(raw))


# ---------------------------------------------------------------------------
# Features: strictly past closes
# ---------------------------------------------------------------------------

def features(close, window, kind):
    """Row t uses close[t-window : t] only (the paper's W_t = X_{t-1}^{t-m}).

    kind: prices | fourier | both. Prices are the window min-max normalized to
    [0, 1]; Fourier features are the DFT amplitude (divided by the window
    length) and phase of the normalized window. The first ``window`` rows
    repeat the first computable row; they are never used for fitting.
    """
    close = np.asarray(close, dtype=float)
    n = len(close)
    win = sliding_window_view(close, window)          # row i covers [i, i+window)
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
    body = np.hstack(parts)                            # body[i] belongs to time i+window
    X = np.vstack([np.repeat(body[:1], window, axis=0), body])[:n]
    return X


def meanrev_z(close, window=MEANREV_WINDOW):
    s = pd.Series(np.asarray(close, dtype=float))
    return ((s - s.rolling(window).mean()) / s.rolling(window).std()).to_numpy()


# ---------------------------------------------------------------------------
# Labels: each segment gets its own cutoff
# ---------------------------------------------------------------------------

def labels_at(close, cutoff, pivot, extra):
    """TP oscillator labels computed from close[:cutoff] only.

    No extra guard or settlement filter is needed: the oscillator is a
    deterministic function of the data before the cutoff, so later pivot
    revisions cannot contaminate it. Keeping provisional pivots near the
    cutoff (the paper's finite-segment view) is what makes impact pivots
    usable in a 60-bar validation window.
    """
    past = close[:cutoff]
    piv = PIVOT_FUNCTIONS[pivot](past, **extra)
    return tp_oscillator(past, alternating(piv))


def segment_labels(close, tr, va, pivot, extra):
    """Training labels (cutoff = validation start) and validation labels (cutoff = test start)."""
    train = labels_at(close, va.start, pivot, extra)[tr]
    valid = labels_at(close, va.stop, pivot, extra)[va]
    return train, valid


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
        ((gt != 1) & (gh > t_high), t_high),       # high false positive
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
    """Exact grid minimization of TpRMSE over T_low < T_high, with diagnostics.

    Returns (T_low, T_high, score, diagnostics). The diagnostics expose the
    degeneracy the optimizer can suffer from: how many grid cells tie with the
    minimum and what the loss would be for the never-trade corner (0, 1).
    """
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
    min_err = err[j]
    ties = int(np.sum(np.isclose(err, min_err, rtol=1e-9, atol=1e-12)))
    err_never = err[0, -1]  # T_low = 0, T_high = 1: never trade
    score = math.sqrt(min_err / used) if used else float("nan")
    diag = {"ties": ties, "err_never": math.sqrt(err_never / used) if used else np.nan}
    return float(TL[j]), float(TH[j]), score, diag


def fit_select(model, Xtr, ytr, Xva, yva, ridge_alpha):
    """Fit one model and select its hyper-parameters/thresholds by validation TpRMSE."""
    if model == "ridge":
        d = Xtr.shape[1]
        w = np.linalg.solve(Xtr.T @ Xtr + ridge_alpha * np.eye(d), Xtr.T @ ytr)
        pred_va = Xva @ w
        t_low, t_high, score, diag = best_thresholds(yva, pred_va)
        return {"predict": lambda X: X @ w, "t_low": t_low, "t_high": t_high,
                "score": score, "params": {"alpha": ridge_alpha}, **diag}

    best = None
    for C in SVR_GRID["C"]:
        for gamma in SVR_GRID["gamma"]:
            for eps in SVR_GRID["epsilon"]:
                svr = SVR(kernel="rbf", C=C, gamma=gamma, epsilon=eps).fit(Xtr, ytr)
                pred_va = svr.predict(Xva)
                t_low, t_high, score, diag = best_thresholds(yva, pred_va)
                if best is None or score < best["score"]:
                    best = {"predict": svr.predict, "t_low": t_low, "t_high": t_high,
                            "score": score, "params": {"C": C, "gamma": gamma,
                                                       "epsilon": eps}, **diag}
    return best


# ---------------------------------------------------------------------------
# Trading: continuous account, carried across windows
# ---------------------------------------------------------------------------

class Account:
    """All-in account with explicit entries, exits, open position and P&L split."""

    def __init__(self):
        self.wealth = 1.0          # cash when flat
        self.pos = 0              # -1, 0, 1
        self.units = 0.0
        self.entry = 0.0
        self.realized = 0.0        # cumulative realized PnL (wealth units)
        self.entries = 0
        self.exits = 0
        self.trades = []          # return of every completed trade
        self.trade_start = 1.0
        self.dead = False

    def _open(self, pos, price):
        self.units = self.wealth / price
        self.entry = price
        self.pos = pos
        self.trade_start = self.wealth
        self.entries += 1

    def _close(self, pnl):
        self.wealth += pnl
        self.realized += pnl
        self.trades.append(self.wealth / self.trade_start - 1)
        self.exits += 1
        self.pos, self.units = 0, 0.0

    def wipe(self):
        """Margin call: the account is gone. Counts the open position as a lost trade."""
        if self.pos != 0:
            self.trades.append(-1.0)
            self.exits += 1
        self.wealth, self.pos, self.units = 0.0, 0, 0.0
        self.realized = -1.0  # the whole initial capital is lost
        self.dead = True

    def step(self, open_, close, spread, action):
        """Execute ``action`` at the open, then mark to the close.

        buy: cover a short / open a long (pays the spread when buying),
        sell: close a long / open a short (receives the bid),
        close: exit whatever position is held.
        """
        if self.dead:
            return 0.0
        if action == "buy":
            if self.pos == -1:
                self._close(self.units * (self.entry - (open_ + spread)))
            if self.pos == 0:
                self._open(1, open_ + spread)
        elif action == "sell":
            if self.pos == 1:
                self._close(self.units * (open_ - self.entry))
            if self.pos == 0:
                self._open(-1, open_)
        elif action == "close":
            if self.pos == 1:
                self._close(self.units * (open_ - self.entry))
            elif self.pos == -1:
                self._close(self.units * (self.entry - (open_ + spread)))
        if self.pos == 1:
            return self.wealth + self.units * (close - self.entry)
        if self.pos == -1:
            return self.wealth + self.units * (self.entry - close)
        return self.wealth


def action_for(model, value, t_low, t_high, pos, side):
    """Desired trade at the open, given the signal at the previous close.

    "sell"/"buy" mean flip-or-open in that direction; "close" exits to cash.
    In long/cash the account never opens a short, in long/short it does.
    """
    if np.isnan(value):
        return None
    if model == "meanrev":  # value is the z-score: oversold -> buy, overbought -> sell
        if value < -MEANREV_ENTRY:
            return "buy" if pos <= 0 else None
        if value > MEANREV_ENTRY:
            if pos < 0:
                return None
            if side == "long-short":
                return "sell"
            return "close" if pos == 1 else None
        if pos == 1 and value > -MEANREV_EXIT:
            return "close"
        if pos == -1 and value < MEANREV_EXIT:
            return "close"
        return None
    if value < t_low and pos <= 0:
        return "buy"
    if value > t_high and pos >= 0:
        if pos == 0:
            return "sell" if side == "long-short" else None
        return "sell" if side == "long-short" else "close"
    return None


def run_account(o, c, s, values, t_lows, t_highs, bounds, model, side):
    """One continuous account over all test windows of a symbol.

    values/t_lows/t_highs are per-bar arrays (thresholds NaN outside a window's
    own test bars); bounds are the window slices. The position carries across
    windows; bar 0 of each window applies no new signal (the previous window
    already acted on its last prediction).
    """
    acc = Account()
    curve = np.zeros(len(c))
    positions = np.zeros(len(c), dtype=int)
    first_bar = bounds[0][0]
    for (start, end) in bounds:
        for i in range(start, end):
            action = None
            if i > first_bar:
                # the previous bar's signal executes here, even across a window
                # boundary (its thresholds belong to the previous window)
                action = action_for(model, values[i - 1], t_lows[i - 1],
                                    t_highs[i - 1], acc.pos, side)
            mark = acc.step(o[i], c[i], s[i], action)
            if mark <= 0:  # margin call: the account is wiped out
                acc.wipe()
                mark = 0.0
            curve[i] = mark
            positions[i] = acc.pos
    return curve, positions, acc


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def sharpe_of(curve):
    prev = curve[:-1]
    daily = np.diff(curve) / np.where(prev > 0, prev, np.nan)
    daily = daily[np.isfinite(daily)]
    sd = daily.std(ddof=1) if len(daily) > 2 else 0.0
    return daily.mean() / sd * math.sqrt(TRADING_DAYS) if sd > 0 else np.nan


def metrics(curve, trades, positions, entries, exits, realized=0.0):
    ret = curve[-1] - 1.0
    mdd = float(np.min(curve / np.maximum.accumulate(curve) - 1)) if np.all(curve > 0) else -1.0
    success = float(np.mean([t > 0 for t in trades])) if len(trades) else np.nan
    return {"ret_pct": ret * 100, "sharpe": sharpe_of(curve), "mdd_pct": mdd * 100,
            "entries": int(entries), "exits": int(exits), "completed": len(trades),
            "open_at_end": int(positions[-1] != 0) if len(positions) else 0,
            "realized_pct": realized * 100,
            "unrealized_pct": (ret - realized) * 100,
            "success": success, "invested_pct": float(np.mean(positions != 0)) * 100}


# ---------------------------------------------------------------------------
# One symbol
# ---------------------------------------------------------------------------

def rolling_windows(n, args):
    out = []
    start = args.n_train + args.n_valid
    while start + args.n_test <= n:
        out.append((start - args.n_train - args.n_valid, start - args.n_valid,
                    start, start + args.n_test))
        start += args.n_test
    return out[:args.max_windows] if args.max_windows else out


def run_symbol(symbol, args):
    extra = pivot_args(args.pivot, args)
    sides = ["long-cash", "long-short"]
    o, c, s = load_symbol(symbol, args.timeframe)
    n = len(c)
    windows = rolling_windows(n, args)
    if not windows:
        print(f"{symbol}: history too short ({n} bars) - skipped", flush=True)
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    feats = {kind: features(c, args.window, kind) for kind in ("prices", "fourier", "both")}
    z = meanrev_z(c)

    # per-bar predictions and thresholds
    values = {m: np.full(n, np.nan) for m in MODEL_ORDER}
    t_lows = {m: np.full(n, np.nan) for m in MODEL_ORDER}
    t_highs = {m: np.full(n, np.nan) for m in MODEL_ORDER}
    values["meanrev"] = z  # signal for meanrev is the z-score itself

    rows = []
    for (tr_s, va_s, te_s, te_e) in windows:
        tr, va, te = slice(tr_s, va_s), slice(va_s, te_s), slice(te_s, te_e)
        train_labels, valid_labels = segment_labels(c, tr, va, args.pivot, extra)
        m_tr, m_va = ~np.isnan(train_labels), ~np.isnan(valid_labels)
        for model, fkind in MODEL_FEATURES.items():
            X = feats[fkind]
            if m_tr.sum() < 50 or m_va.sum() < 5:
                continue
            sel = fit_select(model, X[tr][m_tr], train_labels[m_tr],
                             X[va][m_va], valid_labels[m_va], args.ridge_alpha)
            pred = sel["predict"](X[te])
            values[model][te] = pred
            t_lows[model][te] = sel["t_low"]
            t_highs[model][te] = sel["t_high"]
            rows.append({"symbol": symbol, "window": te_s, "model": model,
                         "t_low": sel["t_low"], "t_high": sel["t_high"],
                         "tp_rmse": sel["score"], "ties": sel.get("ties"),
                         "err_never_trade": sel.get("err_never"),
                         "pred_mean": float(np.mean(pred)), "pred_std": float(np.std(pred)),
                         "pred_min": float(np.min(pred)), "pred_max": float(np.max(pred)),
                         "frac_below_low": float(np.mean(pred < sel["t_low"])),
                         "frac_above_high": float(np.mean(pred > sel["t_high"])),
                         "n_train": int(m_tr.sum()), "n_valid": int(m_va.sum()),
                         **{f"p_{key}": value for key, value in sel["params"].items()}})

    bounds = [(te_s, te_e) for (_, _, te_s, te_e) in windows]
    first, last = bounds[0][0], bounds[-1][1]

    perf = []
    for model in MODEL_ORDER:
        if model == "bah":
            curve = c[first:last] / (o[first] + s[first])
            positions = np.ones(last - first, dtype=int)
            positions[-1] = 0  # the benchmark is liquidated at the end of the range
            for side in sides:
                perf.append({"symbol": symbol, "model": model, "side": side,
                             **metrics(curve, [curve[-1] - 1], positions, 1, 1,
                                       curve[-1] - 1)})
            continue
        for side in sides:
            full, positions, acc = run_account(o, c, s, values[model], t_lows[model],
                                               t_highs[model], bounds, model, side)
            perf.append({"symbol": symbol, "model": model, "side": side,
                         **metrics(full[first:last], acc.trades, positions[first:last],
                                   acc.entries, acc.exits, acc.realized)})
    print(f"{symbol}: {len(windows)} windows done", flush=True)

    preds = []
    if args.save_preds:
        for model in MODEL_ORDER:
            if model == "bah":
                continue
            for (te_s, te_e) in bounds:
                preds.append(pd.DataFrame({"symbol": symbol, "model": model,
                                           "bar": np.arange(te_s, te_e),
                                           "pred": values[model][te_s:te_e]}))
        preds = pd.concat(preds, ignore_index=True)
    return pd.DataFrame(perf), pd.DataFrame(rows), preds


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def summarize(perf):
    cross = []
    for (model, side), group in perf.groupby(["model", "side"]):
        cross.append({"model": model, "side": side, "symbols": len(group),
                      "mean_sharpe": group["sharpe"].mean(),
                      "median_sharpe": group["sharpe"].median(),
                      "mean_ret_pct": group["ret_pct"].mean(),
                      "symbols_positive_pct": (group["ret_pct"] > 0).mean() * 100,
                      "entries": int(group["entries"].sum()),
                      "exits": int(group["exits"].sum()),
                      "open_at_end": int(group["open_at_end"].sum())})
    cross = pd.DataFrame(cross).sort_values(["side", "mean_sharpe"], ascending=[True, False])

    tests = []
    for side in sorted(perf["side"].unique()):
        wide = perf[perf["side"] == side].pivot(index="symbol", columns="model",
                                               values="sharpe")
        for a, b in [("svr_both", "ridge"), ("svr_both", "svr_prices"),
                     ("svr_both", "svr_fourier"), ("svr_both", "bah"),
                     ("svr_both", "meanrev"), ("ridge", "bah"), ("meanrev", "bah")]:
            if a not in wide or b not in wide:
                continue
            pair = wide[[a, b]].dropna()
            if len(pair) < 6 or np.allclose(pair[a], pair[b]):
                p = float("nan")
            else:
                p = wilcoxon(pair[a], pair[b]).pvalue
            tests.append({"side": side, "a": a, "b": b, "symbols": len(pair),
                          "median_diff": (pair[a] - pair[b]).median(), "p_value": p})
    return cross, pd.DataFrame(tests)


def resim(args):
    """Rebuild the trading performance from saved predictions (no refitting)."""
    preds = pd.read_csv(REPORTS_DIR / "tp_svr_preds.csv.gz")
    windows = pd.read_csv(RESULTS_DIR / f"tp_svr_corrected_{args.timeframe}_windows.csv")
    perf = []
    for symbol in sorted(preds["symbol"].unique()):
        o, c, s = load_symbol(symbol, args.timeframe)
        n = len(c)
        bounds = [(a[2], a[3]) for a in rolling_windows(n, args)]
        values = {m: np.full(n, np.nan) for m in MODEL_ORDER}
        lows = {m: np.full(n, np.nan) for m in MODEL_ORDER}
        highs = {m: np.full(n, np.nan) for m in MODEL_ORDER}
        for model, group in preds[preds["symbol"] == symbol].groupby("model"):
            bars = group["bar"].to_numpy(dtype=int)
            values[model][bars] = group["pred"].to_numpy()
        for model, group in windows[windows["symbol"] == symbol].groupby("model"):
            for _, row in group.iterrows():
                a = int(row["window"])
                lows[model][a:a + args.n_test] = row["t_low"]
                highs[model][a:a + args.n_test] = row["t_high"]
        first, last = bounds[0][0], bounds[-1][1]

        curve = c[first:last] / (o[first] + s[first])
        positions = np.ones(last - first, dtype=int)
        positions[-1] = 0
        for side in ("long-cash", "long-short"):
            perf.append({"symbol": symbol, "model": "bah", "side": side,
                         **metrics(curve, [curve[-1] - 1], positions, 1, 1, curve[-1] - 1)})
        for model in MODEL_ORDER:
            if model == "bah":
                continue
            for side in ("long-cash", "long-short"):
                full, pos, acc = run_account(o, c, s, values[model], lows[model],
                                             highs[model], bounds, model, side)
                perf.append({"symbol": symbol, "model": model, "side": side,
                             **metrics(full[first:last], acc.trades, pos[first:last],
                                       acc.entries, acc.exits, acc.realized)})
        print(f"{symbol}: re-simulated", flush=True)

    perf = pd.DataFrame(perf)
    cross, tests = summarize(perf)
    out_path = Path(args.out) if args.out else RESULTS_DIR / f"tp_svr_corrected_{args.timeframe}.csv"
    perf.to_csv(out_path, index=False)
    tests.to_csv(out_path.with_name(out_path.stem + "_tests.csv"), index=False)
    fmt = lambda v: f"{v:+.2f}" if pd.notna(v) else "  - "
    for side in sorted(cross["side"].unique()):
        print(f"\n=== {side}: comparison ({perf['symbol'].nunique()} symbols) ===")
        sub = cross[cross["side"] == side].set_index("model").reindex(
            [m for m in MODEL_ORDER if m in set(cross["model"])])
        print(f"{'model':12} {'mean SR':>8} {'med SR':>8} {'ret%':>8} {'sym +%':>7} "
              f"{'entries':>8} {'exits':>7} {'open':>5}")
        for model, row in sub.iterrows():
            print(f"{model:12} {fmt(row['mean_sharpe']):>8} {fmt(row['median_sharpe']):>8} "
                  f"{fmt(row['mean_ret_pct']):>8} {row['symbols_positive_pct']:>6.0f}% "
                  f"{int(row['entries']):>8} {int(row['exits']):>7} {int(row['open_at_end']):>5}")
    print("\n=== paired Wilcoxon signed-rank tests over symbols (OOS Sharpe) ===")
    print(tests.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nper-symbol performance: {out_path}")


def main():
    args = parse_args()
    if args.resim:
        resim(args)
        return
    if args.jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            out = list(pool.map(run_symbol, args.symbols, [args] * len(args.symbols)))
    else:
        out = [run_symbol(symbol, args) for symbol in args.symbols]

    perf = pd.concat([p for p, _, _ in out if not p.empty], ignore_index=True)
    windows = pd.concat([w for _, w, _ in out if not w.empty], ignore_index=True)
    if args.save_preds:
        preds = pd.concat([d for _, _, d in out if not d.empty], ignore_index=True)
        REPORTS_DIR.mkdir(exist_ok=True)
        preds.to_csv(REPORTS_DIR / "tp_svr_preds.csv.gz", index=False, compression="gzip")
        print(f"\npredictions: {REPORTS_DIR / 'tp_svr_preds.csv.gz'}")

    cross, tests = summarize(perf)
    RESULTS_DIR.mkdir(exist_ok=True)
    out_path = Path(args.out) if args.out else RESULTS_DIR / f"tp_svr_replication_{args.timeframe}.csv"
    perf.to_csv(out_path, index=False)
    windows.to_csv(out_path.with_name(out_path.stem + "_windows.csv"), index=False)

    fmt = lambda v: f"{v:+.2f}" if pd.notna(v) else "  - "
    for side in sorted(cross["side"].unique()):
        print(f"\n=== {side}: comparison ({len(args.symbols)} symbols) ===")
        sub = cross[cross["side"] == side].set_index("model").reindex(
            [m for m in MODEL_ORDER if m in set(cross["model"])])
        print(f"{'model':12} {'mean SR':>8} {'med SR':>8} {'ret%':>8} {'sym +%':>7} "
              f"{'entries':>8} {'exits':>7} {'open':>5}")
        for model, row in sub.iterrows():
            print(f"{model:12} {fmt(row['mean_sharpe']):>8} {fmt(row['median_sharpe']):>8} "
                  f"{fmt(row['mean_ret_pct']):>8} {row['symbols_positive_pct']:>6.0f}% "
                  f"{int(row['entries']):>8} {int(row['exits']):>7} {int(row['open_at_end']):>5}")

    print("\n=== paired Wilcoxon signed-rank tests over symbols (OOS Sharpe) ===")
    print(tests.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(f"\nper-symbol performance: {out_path}")
    print(f"per-window model selections: {out_path.with_name(out_path.stem + '_windows.csv')}")


if __name__ == "__main__":
    main()

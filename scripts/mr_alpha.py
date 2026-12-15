"""Mean-reversion alpha study on D1 FX/metals (Phases 3-7).

Hypothesis: extreme deviations from the 96-bar rolling z-score predict
subsequent returns, possibly conditional on regime.

Reported:
  * ICs (Pearson/Spearman) against executable forward returns (entry at the
    next open) for 1..40 bars, with HAC t-stats and a calendar-time block
    bootstrap across instruments, BH-adjusted;
  * conditional forward returns by |z| bucket and by z sign, deciles,
    extreme-decile spreads, P(positive), MAE/MFE, time to revert and the
    share of extremes that never revert;
  * regime conditioning: volatility tercile, trend (efficiency ratio) tercile
    and the confirmed turning-point regime, all causal with past-only
    percentile thresholds;
  * stability: by decade, FX vs metals, leave-one-instrument-out;
  * a simple, fixed-parameter strategy family (z entry +-2, four exits,
    long/short/long-only/short-only, spread costs at 1x/1.5x/2x) and
    equal-weight / volatility-targeted portfolios with full metrics.

Everything here is exploratory: the z-score parameters were examined in this
project before, so no result below is a holdout.

Usage:
    python scripts/mr_alpha.py
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import combine_pvalues, spearmanr
from statsmodels.regression.linear_model import OLS
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_backtest import DATA_DIR, POINTS
from tp_svr_replication import Account, load_symbol

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
SYMBOLS = sorted(POINTS)
HORIZONS = [1, 3, 5, 10, 15, 20, 30, 40]
PRIMARY_H = 20
ZWIN = 96
ENTRY_Z, EXIT_Z, MAX_HOLD = 2.0, 0.5, 40
TRADING_DAYS = 252
SEED = 11


# ---------------------------------------------------------------------------
# Data and causal indicators
# ---------------------------------------------------------------------------

def zscore(close, window=ZWIN):
    s = pd.Series(close)
    return ((s - s.rolling(window).mean()) / s.rolling(window).std()).to_numpy()


def forward_return(open_, close, h):
    n = len(close)
    fwd = np.full(n, np.nan)
    if n > h:
        fwd[:n - h] = close[h:] / open_[1:n - h + 1] - 1
    return fwd


def causal_percentile(series, window=2000, min_periods=500):
    """Percentile rank of the current value inside its own past window."""
    s = pd.Series(series)
    rank = s.rolling(window, min_periods=min_periods).apply(
        lambda x: (x[-1] > x[:-1]).mean(), raw=True)
    return rank.to_numpy()


def efficiency_ratio(close, window=96):
    change = np.abs(np.diff(close, prepend=close[0]))
    path = pd.Series(change).rolling(window).sum().to_numpy()
    net = pd.Series(close).diff(window).abs().to_numpy()
    return np.where(path > 0, net / path, np.nan)


def tp_regime(close, k=12):
    """Dow-style confirmed regime (same rule as strategies.turning_point_regime)."""
    high = low = close
    s = pd.Series(close)
    win = 2 * k + 1
    sh_conf = s.shift(k).eq(s.rolling(win).max()).to_numpy()
    sl_conf = s.shift(k).eq(s.rolling(win).min()).to_numpy()
    swings_h, swings_l = [], []
    regime = np.zeros(len(close))
    for i in range(len(close)):
        if sh_conf[i]:
            swings_h = (swings_h + [close[i - k]])[-2:]
        if sl_conf[i]:
            swings_l = (swings_l + [close[i - k]])[-2:]
        if len(swings_h) == 2 and len(swings_l) == 2:
            if swings_h[1] > swings_h[0] and swings_l[1] > swings_l[0]:
                regime[i] = 1
            elif swings_h[1] < swings_h[0] and swings_l[1] < swings_l[0]:
                regime[i] = -1
    return regime


def load_all():
    data = {}
    for symbol in SYMBOLS:
        o, c, s = load_symbol(symbol, "D1")
        raw = pd.read_csv(DATA_DIR / f"{symbol}_D1.csv", usecols=["datetime", "high", "low"],
                          parse_dates=["datetime"])
        data[symbol] = {"open": o, "close": c, "spread": s, "z": zscore(c),
                        "dates": raw["datetime"], "high": raw["high"].to_numpy(float),
                        "low": raw["low"].to_numpy(float),
                        "er": efficiency_ratio(c),
                        "vol": pd.Series(np.diff(c, prepend=c[0]) / c).rolling(63).std().to_numpy(),
                        "regime": tp_regime(c)}
    return data


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------

def bootstrap_mean_ci(values, n_boot=2000, seed=SEED):
    values = np.asarray(values, float)
    values = values[np.isfinite(values)]
    if len(values) < 6:
        return np.nan, np.nan
    rng = np.random.default_rng(seed)
    means = np.array([rng.choice(values, len(values), replace=True).mean()
                      for _ in range(n_boot)])
    return np.quantile(means, 0.025), np.quantile(means, 0.975)


def hac_p(x, y, maxlags):
    d = pd.DataFrame({"x": x, "y": y}).dropna()
    if len(d) < 100:
        return np.nan, np.nan
    fit = OLS(d["y"], np.c_[np.ones(len(d)), d["x"]]).fit(cov_type="HAC",
                                                         cov_kwds={"maxlags": maxlags})
    return float(fit.tvalues.iloc[1]), float(fit.pvalues.iloc[1])


# ---------------------------------------------------------------------------
# Phase 3: ICs, conditional returns, excursions
# ---------------------------------------------------------------------------

def calendar_bootstrap_ic(data, horizon, block=250, n_boot=500, seed=SEED):
    """Synchronized calendar-time block bootstrap of the mean rank IC.

    Blocks are consecutive calendar spans shared by all instruments (so
    cross-instrument dependence is preserved). Per instrument and block the
    sufficient statistics of the rank correlation are precomputed, so each
    replicate is exact Pearson-on-ranks for the resampled rows.
    """
    stats = {}
    for sym, d in data.items():
        fwd = forward_return(d["open"], d["close"], horizon)
        mask = np.isfinite(d["z"]) & np.isfinite(fwd)
        if mask.sum() < 500:
            continue
        stats[sym] = (d["dates"].to_numpy()[mask],
                      pd.Series(d["z"][mask]).rank().to_numpy(),
                      pd.Series(fwd[mask]).rank().to_numpy())
    if len(stats) < 5:
        return np.nan, np.nan, np.nan
    union = np.unique(np.concatenate([v[0] for v in stats.values()]))
    n_blocks = len(union) // block + 1
    prepared = {}
    for sym, (dates, x, y) in stats.items():
        bid = (np.searchsorted(union, dates) // block).astype(int)
        prepared[sym] = tuple(np.bincount(bid, weights=w, minlength=n_blocks)
                              for w in (np.ones_like(x), x, y, x * x, y * y, x * y))
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(n_boot):
        counts = np.bincount(rng.integers(0, n_blocks, n_blocks), minlength=n_blocks)
        ics = []
        for (nb, sx, sy, sxx, syy, sxy) in prepared.values():
            nn = nb @ counts
            if nn < 100:
                continue
            mx, my = (sx @ counts) / nn, (sy @ counts) / nn
            vx = (sxx @ counts) / nn - mx * mx
            vy = (syy @ counts) / nn - my * my
            cxy = (sxy @ counts) / nn - mx * my
            if vx > 0 and vy > 0:
                ics.append(cxy / math.sqrt(vx * vy))
        if ics:
            means.append(np.mean(ics))
    means = np.asarray(means)
    if len(means) < 50:
        return np.nan, np.nan, np.nan
    p = 2 * min((means <= 0).mean(), (means >= 0).mean())
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975)), float(p)


def ic_analysis(data):
    rows = []
    for symbol, d in data.items():
        for h in HORIZONS:
            fwd = forward_return(d["open"], d["close"], h)
            mask = np.isfinite(d["z"]) & np.isfinite(fwd)
            if mask.sum() < 500:
                continue
            rho = spearmanr(d["z"][mask], fwd[mask]).statistic
            r = np.corrcoef(d["z"][mask], fwd[mask])[0, 1]
            t, p = hac_p(d["z"][mask], fwd[mask], h)
            rows.append({"symbol": symbol, "horizon": h, "n": int(mask.sum()),
                         "ic_spearman": rho, "ic_pearson": r,
                         "hac_t": t, "p_hac": p})
    ic = pd.DataFrame(rows)
    summ = (ic.groupby("horizon")
              .agg(mean_ic=("ic_spearman", "mean"), median_ic=("ic_spearman", "median"),
                   mean_pearson=("ic_pearson", "mean"), mean_hac_t=("hac_t", "mean"),
                   symbols=("symbol", "nunique")).reset_index())
    # aggregate test: Fisher-combine the per-instrument HAC p-values, then BH.
    # (Per-instrument HAC results stay in the ic table for separate reporting.)
    p_comb = []
    for h in summ["horizon"]:
        ps = ic.loc[ic["horizon"] == h, "p_hac"].to_numpy()
        ps = ps[np.isfinite(ps)]
        p_comb.append(combine_pvalues(ps, method="fisher")[1] if len(ps) >= 5 else np.nan)
    summ["p_value"] = p_comb
    q = np.full(len(summ), np.nan)
    ok = np.isfinite(summ["p_value"])
    if ok.any():
        q[ok] = multipletests(summ.loc[ok, "p_value"], method="fdr_bh")[1]
    summ["q_value"] = q
    # synchronized calendar-time block bootstrap, with block-length sensitivity
    boots = {b: [calendar_bootstrap_ic(data, h, block=b) for h in summ["horizon"]]
             for b in (125, 250, 500)}
    summ["ci_low"], summ["ci_high"], summ["p_boot"] = (list(v) for v in zip(*boots[250]))
    summ["p_boot_125"] = [v[2] for v in boots[125]]
    summ["p_boot_500"] = [v[2] for v in boots[500]]
    return ic, summ


def conditional_by_z(data):
    edges = [1.0, 1.5, 2.0, 2.5, 3.0, np.inf]
    rows = []
    for symbol, d in data.items():
        fwd = forward_return(d["open"], d["close"], PRIMARY_H)
        z = d["z"]
        for sign, label in ((1, "short_extreme"), (-1, "long_extreme")):
            for lo, hi in zip(edges[:-1], edges[1:]):
                mask = np.isfinite(z) & np.isfinite(fwd) & (sign * z >= lo) & (sign * z < hi)
                if mask.sum() < 30:
                    continue
                rows.append({"symbol": symbol, "direction": label, "bucket": f"{lo}-{hi}",
                             "n": int(mask.sum()), "mean_fwd_pct": fwd[mask].mean() * 100,
                             "p_positive": float((fwd[mask] > 0).mean())})
    cond = pd.DataFrame(rows)
    summ = (cond.groupby(["direction", "bucket"])
              .agg(symbols=("symbol", "nunique"), bars=("n", "sum"),
                   mean_fwd_pct=("mean_fwd_pct", "mean"),
                   p_positive=("p_positive", "mean")).reset_index())
    return cond, summ


def deciles(data):
    rows = []
    for symbol, d in data.items():
        fwd = forward_return(d["open"], d["close"], PRIMARY_H)
        mask = np.isfinite(d["z"]) & np.isfinite(fwd)
        if mask.sum() < 500:
            continue
        zz, ff = d["z"][mask], fwd[mask]
        dec = pd.qcut(pd.Series(zz).rank(method="first"), 10, labels=False)
        for k in range(10):
            rows.append({"symbol": symbol, "decile": k,
                         "mean_fwd_pct": ff[dec == k].mean() * 100,
                         "p_positive": float((ff[dec == k] > 0).mean())})
    per = pd.DataFrame(rows)
    summ = (per.groupby("decile").agg(mean_fwd_pct=("mean_fwd_pct", "mean"),
                                      p_positive=("p_positive", "mean")).reset_index())
    mono = spearmanr(summ["decile"], summ["mean_fwd_pct"]).statistic
    spread = summ["mean_fwd_pct"].iloc[-1] - summ["mean_fwd_pct"].iloc[0]
    return summ, float(mono), float(spread)


def excursions(data, cap=MAX_HOLD):
    """MAE/MFE, time to revert and never-revert share for z crossings of +-2.

    Entry at the next executable open, intrabar highs/lows, exactly ``cap``
    future bars, and right-censored observations reported separately. Returns
    are gross; the net column subtracts one spread (one round trip).
    """
    rows = []
    for symbol, d in data.items():
        z, o, hi, lo, sp = d["z"], d["open"], d["high"], d["low"], d["spread"]
        n = len(z)
        for i in range(1, n - 1):
            if not (np.isfinite(z[i - 1]) and np.isfinite(z[i])):
                continue
            if z[i - 1] > -ENTRY_Z >= z[i]:
                direction = 1     # long entry at the next open
            elif z[i - 1] < ENTRY_Z <= z[i]:
                direction = -1    # short entry at the next open
            else:
                continue
            entry = o[i + 1]
            end = i + 1 + cap        # exactly cap future bars: i+1 .. i+cap
            if end > n or entry <= 0:
                censored = True
                end = n
            else:
                censored = False
            bars_hi, bars_lo = hi[i + 1:end], lo[i + 1:end]
            if len(bars_hi) == 0:
                continue
            if direction == 1:
                mae = float(bars_lo.min() / entry - 1)
                mfe = float(bars_hi.max() / entry - 1)
            else:
                mae = float(-(bars_hi.max() / entry - 1))
                mfe = float(-(bars_lo.min() / entry - 1))
            seg_z = z[i + 1:end]
            hit = np.flatnonzero(seg_z >= 0) if direction == 1 else np.flatnonzero(seg_z <= 0)
            ret_gross = (o[end] if end < n else d["close"][end - 1]) / entry - 1
            ret_gross *= direction
            net_cost = sp[i + 1] / entry
            rows.append({"symbol": symbol, "direction": "long" if direction == 1 else "short",
                         "bars": len(bars_hi), "censored": censored,
                         "mae_pct": mae * 100, "mfe_pct": mfe * 100,
                         "bars_to_revert": int(hit[0]) if len(hit) else np.nan,
                         "reverted": bool(len(hit)),
                         "ret_gross_pct": ret_gross * 100,
                         "ret_net_pct": (ret_gross - net_cost) * 100})
    ex = pd.DataFrame(rows)
    summ = (ex.groupby("direction")
              .agg(entries=("symbol", "count"),
                   censored_pct=("censored", lambda s: s.mean() * 100),
                   mae_pct=("mae_pct", "mean"), mfe_pct=("mfe_pct", "mean"),
                   median_bars_to_revert=("bars_to_revert", "median"),
                   never_reverted_pct=("reverted", lambda s: (1 - s.mean()) * 100),
                   ret_gross_pct=("ret_gross_pct", "mean"),
                   ret_net_pct=("ret_net_pct", "mean")).reset_index())
    return ex, summ


# ---------------------------------------------------------------------------
# Phase 4: regime conditioning
# ---------------------------------------------------------------------------

def regime_ic(data):
    rows = []
    for symbol, d in data.items():
        fwd = forward_return(d["open"], d["close"], PRIMARY_H)
        vol_pct = causal_percentile(d["vol"])
        er_pct = causal_percentile(d["er"])
        base = np.isfinite(d["z"]) & np.isfinite(fwd)
        for name, values in [("vol", vol_pct), ("trend_er", er_pct), ("tp_regime", d["regime"])]:
            buckets = ([-1, 0, 1] if name == "tp_regime"
                       else [(0, 1 / 3), (1 / 3, 2 / 3), (2 / 3, 1)])
            for bucket in buckets:
                if name == "tp_regime":
                    mask = base & (values == bucket)
                    label = str(int(bucket))
                else:
                    lo, hi = bucket
                    mask = base & (values > lo) & (values <= hi)
                    label = f"{lo:.2f}-{hi:.2f}"
                if mask.sum() < 500:
                    continue
                rows.append({"symbol": symbol, "regime": name, "bucket": label,
                             "n": int(mask.sum()),
                             "ic": spearmanr(d["z"][mask], fwd[mask]).statistic,
                             "mean_extreme_fwd_pct": fwd[mask][np.abs(d["z"][mask]) >= 2].mean() * 100
                             if (np.abs(d["z"][mask]) >= 2).sum() >= 20 else np.nan})
    per = pd.DataFrame(rows)
    summ = (per.groupby(["regime", "bucket"])
              .agg(symbols=("symbol", "nunique"), bars=("n", "sum"),
                   mean_ic=("ic", "mean"), mean_extreme_fwd_pct=("mean_extreme_fwd_pct", "mean"))
              .reset_index())
    return per, summ


def stability(data):
    rows = []
    for symbol, d in data.items():
        fwd = forward_return(d["open"], d["close"], PRIMARY_H)
        mask = np.isfinite(d["z"]) & np.isfinite(fwd)
        years = d["dates"].dt.year.to_numpy()
        for period, lo, hi in [("pre-1999", 0, 1999), ("1999-2009", 1999, 2010),
                               ("2010-2019", 2010, 2020), ("2020-2026", 2020, 2100)]:
            m = mask & (years >= lo) & (years < hi)
            if m.sum() < 300:
                continue
            rows.append({"symbol": symbol, "period": period,
                         "ic": spearmanr(d["z"][m], fwd[m]).statistic, "n": int(m.sum())})
    per = pd.DataFrame(rows)
    summ = per.groupby("period").agg(mean_ic=("ic", "mean"), symbols=("symbol", "nunique")).reset_index()
    return per, summ


# ---------------------------------------------------------------------------
# Phase 5-7: strategies and portfolios
# ---------------------------------------------------------------------------

def strategy_returns(o, c, s, z, side, exit_rule, cost_mult=1.0):
    """Daily strategy returns with next-open execution, exact bid/ask accounting.

    Uses the same all-in Account as the SVR replication: buys pay the ask,
    sells receive the bid, so completed-trade returns include the exit cost
    and equity reconciles with the trade log by construction.

    exit_rule: zero | half | hold10 | hold20 | max40
    """
    acc = Account()
    n = len(c)
    curve = np.ones(n)
    positions = np.zeros(n, dtype=int)
    spread = s * cost_mult
    held = 0
    end, failed = n, False
    for i in range(1, n):
        sig = z[i - 1]
        action = None
        if np.isfinite(sig):
            if acc.pos == 0:
                if sig <= -ENTRY_Z and side in ("long-short", "long-only"):
                    action = "buy"
                elif sig >= ENTRY_Z and side in ("long-short", "short-only"):
                    action = "sell"
            else:
                held += 1
                exit_now = {
                    "zero": sig * acc.pos >= 0,
                    "half": acc.pos * sig >= -EXIT_Z,
                    "hold10": held >= 10,
                    "hold20": held >= 20,
                    "max40": held >= MAX_HOLD,
                }[exit_rule]
                if exit_now:
                    action = "close"
                    held = 0
        curve[i] = acc.step(o[i], c[i], spread[i], action)
        positions[i] = acc.pos
        if acc.pos != 0 and held == 0:
            held = 0  # a new position starts counting on its next bar
        if curve[i] <= 0 or acc.wealth <= 0:
            # Insolvency convention: the economic mark (possibly negative - no
            # limited liability is assumed) is kept as the terminal equity for
            # every remaining bar. No position can be opened afterwards and no
            # return is compounded. This prevents the old artificial recovery
            # where unused curve elements stayed at their 1.0 initialization.
            failed, end = True, i + 1
            acc.wipe()
            positions[i] = 0
            break
    if failed:
        curve[end:] = curve[end - 1]
    rets = np.zeros(n)
    prev = curve[:-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.diff(curve) / prev
    rets[1:] = np.where(np.isfinite(r), r, 0.0)
    return rets, positions, acc.trades


def portfolio_metrics(rets, positions=None, trades=None, annual=TRADING_DAYS):
    rets = np.asarray(rets, float)
    eq = np.cumprod(1 + rets)
    years = len(rets) / annual
    cagr = eq[-1] ** (1 / years) - 1 if years > 0 and eq[-1] > 0 else np.nan
    vol = rets.std(ddof=1) * math.sqrt(annual)
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(annual) if rets.std(ddof=1) > 0 else np.nan
    # downside deviation against a 0 target over *all* observations
    downside = math.sqrt(np.mean(np.minimum(rets, 0.0) ** 2))
    sortino = rets.mean() / downside * math.sqrt(annual) if downside > 0 else np.nan
    dd = eq / np.maximum.accumulate(eq) - 1
    mdd = dd.min()
    # drawdown duration: longest run below the previous peak
    under = dd < 0
    longest = cur = 0
    for u in under:
        cur = cur + 1 if u else 0
        longest = max(longest, cur)
    calmar = cagr / abs(mdd) if mdd < 0 else np.nan
    gains, losses = rets[rets > 0].sum(), -rets[rets < 0].sum()
    pf = gains / losses if losses > 0 else np.nan
    out = {"cagr_pct": cagr * 100, "vol_pct": vol * 100, "sharpe": sharpe,
           "sortino": sortino, "mdd_pct": mdd * 100, "dd_duration_bars": longest,
           "calmar": calmar, "profit_factor": pf, "daily_expectancy_pct": rets.mean() * 100}
    if positions is not None:
        pos = np.asarray(positions, float)
        out["exposure_pct"] = float(np.mean(pos != 0) * 100)
        out["turnover_per_year"] = float(np.mean(np.abs(np.diff(np.r_[0, pos]))) * annual)
    if trades is not None and len(trades):
        tr = np.asarray(trades, float)
        out["trade_expectancy_pct"] = tr.mean() * 100
        out["win_rate_pct"] = float((tr > 0).mean() * 100)
        out["avg_win_pct"] = float(tr[tr > 0].mean() * 100) if (tr > 0).any() else np.nan
        out["avg_loss_pct"] = float(tr[tr < 0].mean() * 100) if (tr < 0).any() else np.nan
        out["trade_count"] = len(tr)
    return out


def vt_weights(mat, target=0.10, window=60, cap=3.0):
    """Volatility-target weights using lagged volatility estimates only.

    The volatility of bar t is estimated from returns up to t-1 (shift(1)), so
    the weight applied at t cannot use the return it is applied to.
    """
    vol = mat.rolling(window, min_periods=window // 2).std().shift(1)
    return (target / math.sqrt(TRADING_DAYS) / vol).clip(upper=cap)


def run_strategies(data):
    rows = []
    for symbol, d in data.items():
        for side in ("long-short", "long-only", "short-only"):
            for exit_rule in ("zero", "half", "hold10", "hold20", "max40"):
                rets, positions, trades = strategy_returns(d["open"], d["close"],
                                                           d["spread"], d["z"], side, exit_rule)
                rows.append({"symbol": symbol, "side": side, "exit": exit_rule,
                             **portfolio_metrics(rets, positions, trades)})
    per = pd.DataFrame(rows)
    summ = (per.groupby(["side", "exit"])
              .agg(sharpe=("sharpe", "mean"), ret_cagr=("cagr_pct", "mean"),
                   mdd=("mdd_pct", "mean"), symbols_positive=("sharpe", lambda s: (s > 0).sum()))
              .reset_index().sort_values("sharpe", ascending=False))
    return per, summ


def run_portfolios(data):
    rows = []
    for side in ("long-short", "long-only", "short-only"):
        for exit_rule in ("zero", "half"):
            per_sym = {}
            positions, trades_all = [], []
            for symbol, d in data.items():
                rets, pos, trades = strategy_returns(d["open"], d["close"], d["spread"],
                                                     d["z"], side, exit_rule)
                per_sym[symbol] = pd.Series(rets, index=d["dates"])
                positions.append(pos)
                trades_all.extend(trades)
            mat = pd.DataFrame(per_sym).fillna(0.0)  # calendar-time aligned
            exposure = float(np.mean([np.mean(p != 0) for p in positions]) * 100)
            eq_w = mat.mean(axis=1)
            rows.append({"portfolio": "equal_weight", "side": side, "exit": exit_rule,
                         **portfolio_metrics(eq_w.to_numpy(), trades=trades_all),
                         "exposure_pct": exposure, "cash_pct": 100 - exposure})
            vt = (mat * vt_weights(mat)).mean(axis=1).fillna(0.0)
            rows.append({"portfolio": "vol_targeted", "side": side, "exit": exit_rule,
                         **portfolio_metrics(vt.to_numpy(), trades=trades_all),
                         "exposure_pct": exposure, "cash_pct": 100 - exposure})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    data = load_all()
    print(f"loaded {len(data)} symbols")

    ic, ic_summ = ic_analysis(data)
    print("\n=== IC of z against forward returns (mean over symbols) ===")
    print(ic_summ.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    cond, cond_summ = conditional_by_z(data)
    print(f"\n=== conditional {PRIMARY_H}-bar forward return by |z| bucket (%) ===")
    print(cond_summ.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    dec, mono, spread = deciles(data)
    print(f"\n=== z deciles ({PRIMARY_H}-bar fwd, %): monotonicity {mono:+.2f}, "
          f"D10-D1 {spread:+.3f}% ===")
    print(dec.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    ex, ex_summ = excursions(data)
    print("\n=== excursion stats for +-2 z crossings (cap 40 bars) ===")
    print(ex_summ.to_string(index=False, float_format=lambda v: f"{v:.2f}"))

    reg_per, reg_summ = regime_ic(data)
    print(f"\n=== {PRIMARY_H}-bar IC conditioned on regime ===")
    print(reg_summ.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    st_per, st_summ = stability(data)
    print("\n=== IC stability by period ===")
    print(st_summ.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    strat_per, strat_summ = run_strategies(data)
    print("\n=== strategy family (mean per-symbol metrics) ===")
    print(strat_summ.head(12).to_string(index=False, float_format=lambda v: f"{v:+.2f}"))

    port = run_portfolios(data)
    print("\n=== portfolios ===")
    print(port.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))

    RESULTS.mkdir(exist_ok=True)
    ic.to_csv(RESULTS / "mr_ic.csv", index=False)
    ic_summ.to_csv(RESULTS / "mr_ic_summary.csv", index=False)
    cond_summ.to_csv(RESULTS / "mr_conditional_z.csv", index=False)
    dec.to_csv(RESULTS / "mr_deciles.csv", index=False)
    ex_summ.to_csv(RESULTS / "mr_excursions.csv", index=False)
    reg_summ.to_csv(RESULTS / "mr_regimes.csv", index=False)
    st_summ.to_csv(RESULTS / "mr_stability.csv", index=False)
    strat_per.to_csv(RESULTS / "mr_strategies.csv", index=False)
    port.to_csv(RESULTS / "mr_portfolios.csv", index=False)
    print(f"\nsaved to {RESULTS}/mr_*.csv")


if __name__ == "__main__":
    main()

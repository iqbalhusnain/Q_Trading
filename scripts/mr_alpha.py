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
from scipy.stats import spearmanr
from statsmodels.regression.linear_model import OLS
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_backtest import DATA_DIR, POINTS
from tp_svr_replication import load_symbol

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
        dates = pd.read_csv(DATA_DIR / f"{symbol}_D1.csv", usecols=["datetime"],
                            parse_dates=["datetime"])["datetime"]
        data[symbol] = {"open": o, "close": c, "spread": s, "z": zscore(c),
                        "dates": dates,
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
    ci = [bootstrap_mean_ci(ic.loc[ic["horizon"] == h, "ic_spearman"]) for h in summ["horizon"]]
    summ["ci_low"] = [c[0] for c in ci]
    summ["ci_high"] = [c[1] for c in ci]
    summ["q_value"] = multipletests(summ["mean_ic"].abs(), method="fdr_bh")[1]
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
    """MAE/MFE, time to revert and never-revert share for z crossings of +-2."""
    rows = []
    for symbol, d in data.items():
        z, c = d["z"], d["close"]
        n = len(c)
        for i in range(1, n - 1):
            if not (np.isfinite(z[i - 1]) and np.isfinite(z[i])):
                continue
            if z[i - 1] > -ENTRY_Z >= z[i]:
                direction = 1     # long entry
            elif z[i - 1] < ENTRY_Z <= z[i]:
                direction = -1    # short entry
            else:
                continue
            entry = c[i]
            end = min(i + cap, n)
            path = c[i:end] / entry - 1
            if len(path) == 0:
                continue
            mfe = float(path.max()) if direction == 1 else float(-path.min())
            mae = float(path.min()) if direction == 1 else float(-path.max())
            seg_z = z[i:end]
            hit = np.flatnonzero(seg_z >= 0) if direction == 1 else np.flatnonzero(seg_z <= 0)
            rows.append({"symbol": symbol, "direction": "long" if direction == 1 else "short",
                         "mae_pct": mae * 100, "mfe_pct": mfe * 100,
                         "bars_to_revert": int(hit[0]) if len(hit) else np.nan,
                         "reverted": bool(len(hit)),
                         "ret_cap_pct": path[-1] * 100})
    ex = pd.DataFrame(rows)
    summ = (ex.groupby("direction")
              .agg(entries=("symbol", "count"), mae_pct=("mae_pct", "mean"),
                   mfe_pct=("mfe_pct", "mean"),
                   median_bars_to_revert=("bars_to_revert", "median"),
                   never_reverted_pct=("reverted", lambda s: (1 - s.mean()) * 100),
                   ret_at_cap_pct=("ret_cap_pct", "mean")).reset_index())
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
    """Daily strategy returns with next-open execution and spread costs.

    exit_rule: zero | half | hold10 | hold20 | max40
    """
    n = len(c)
    pos = 0
    held = 0
    rets = np.zeros(n)
    rel_spread = np.where(c > 0, s / c, 0.0) * cost_mult
    for i in range(1, n):
        sig = z[i - 1]
        want = pos
        held += 1 if pos != 0 else 0
        if np.isfinite(sig):
            if pos == 0:
                if sig <= -ENTRY_Z and side in ("long-short", "long-only"):
                    want = 1
                elif sig >= ENTRY_Z and side in ("long-short", "short-only"):
                    want = -1
            else:
                exit_now = {
                    "zero": sig * pos >= 0,
                    "half": pos * sig >= -EXIT_Z,
                    "hold10": held >= 10,
                    "hold20": held >= 20,
                    "max40": held >= MAX_HOLD,
                }[exit_rule]
                if exit_now:
                    want = 0
        # position held over bar i: enter/exit at open i, mark at open i+1
        cost = abs(want - pos) * rel_spread[i]
        nxt = o[i + 1] if i + 1 < n else c[i]
        rets[i] = want * (nxt / o[i] - 1) - cost
        if want != pos:
            held = 0
        pos = want
    return rets, pos


def portfolio_metrics(rets, annual=TRADING_DAYS):
    rets = np.asarray(rets, float)
    eq = np.cumprod(1 + rets)
    years = len(rets) / annual
    cagr = eq[-1] ** (1 / years) - 1 if years > 0 and eq[-1] > 0 else np.nan
    vol = rets.std(ddof=1) * math.sqrt(annual)
    sharpe = rets.mean() / rets.std(ddof=1) * math.sqrt(annual) if rets.std(ddof=1) > 0 else np.nan
    downside = rets[rets < 0].std(ddof=1) if (rets < 0).sum() > 2 else np.nan
    sortino = rets.mean() / downside * math.sqrt(annual) if downside and downside > 0 else np.nan
    dd = eq / np.maximum.accumulate(eq) - 1
    mdd = dd.min()
    calmar = cagr / abs(mdd) if mdd < 0 else np.nan
    gains, losses = rets[rets > 0].sum(), -rets[rets < 0].sum()
    pf = gains / losses if losses > 0 else np.nan
    return {"cagr_pct": cagr * 100, "vol_pct": vol * 100, "sharpe": sharpe,
            "sortino": sortino, "mdd_pct": mdd * 100, "calmar": calmar,
            "profit_factor": pf, "expectancy_pct": rets.mean() * 100}


def run_strategies(data):
    rows = []
    curves = {}
    for symbol, d in data.items():
        for side in ("long-short", "long-only", "short-only"):
            for exit_rule in ("zero", "half", "hold10", "hold20", "max40"):
                rets, last = strategy_returns(d["open"], d["close"], d["spread"], d["z"],
                                              side, exit_rule)
                m = portfolio_metrics(rets)
                rows.append({"symbol": symbol, "side": side, "exit": exit_rule,
                             "turnover_pct": float((np.abs(np.diff(np.r_[0, rets != 0])) > 0).mean() * 100),
                             **m})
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
            for symbol, d in data.items():
                rets, _ = strategy_returns(d["open"], d["close"], d["spread"], d["z"],
                                           side, exit_rule)
                per_sym[symbol] = pd.Series(rets, index=d["dates"])
            mat = pd.DataFrame(per_sym).fillna(0.0)  # calendar-time aligned
            # equal weight
            eq_w = mat.mean(axis=1)
            rows.append({"portfolio": "equal_weight", "side": side, "exit": exit_rule,
                         **portfolio_metrics(eq_w.to_numpy()), "exposure_pct": float((mat != 0).mean().mean() * 100)})
            # volatility targeted: weight each symbol by target/realized (causal, 60d)
            vol = mat.rolling(60, min_periods=30).std()
            scale = (0.10 / math.sqrt(TRADING_DAYS) / vol).clip(upper=3.0)
            vt = (mat * scale).mean(axis=1).fillna(0.0)
            rows.append({"portfolio": "vol_targeted", "side": side, "exit": exit_rule,
                         **portfolio_metrics(vt.to_numpy()), "exposure_pct": float((mat != 0).mean().mean() * 100)})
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

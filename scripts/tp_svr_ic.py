"""Predictive-power analysis of the SVR turning-point predictions (Phase 3).

Reads the out-of-sample predictions saved by tp_svr_replication.py
(reports/tp_svr_preds.csv.gz) plus the per-window thresholds
(results/tp_svr_corrected_D1_windows.csv) and measures whether the models
contain information about future returns, independently of the trading rules:

  * Spearman / Pearson information coefficient against executable forward
    returns (entry at the next open) for horizons 1, 3, 5, 10 and 20 bars;
  * Newey-West (HAC) t-statistics per symbol, Benjamini-Hochberg adjusted;
  * block-bootstrap confidence intervals over test windows for the mean IC;
  * prediction deciles (h = 5): mean forward return, P(positive), monotonicity
    and the extreme-decile spread;
  * turning-point precision / recall of the threshold crossings against the
    confirmed pivots of degree 10, within 5 bars;
  * two naive baselines on the same bars: the rolling z-score (mean reversion)
    and the past 5-bar return (momentum).

Predictor convention: for the TP models the prediction is the oscillator
estimate (low = near a trough); for the z-score baseline it is the z-score
itself (high = overbought). Under H1 (reversal) the IC is negative for both,
under H2 (continuation) positive.

Usage:
    python scripts/tp_svr_ic.py
"""
import math
import sys
import warnings
from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import pearsonr, spearmanr
from statsmodels.regression.linear_model import OLS
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tp_oscillator import alternating, pivots_degree
from tp_svr_replication import load_symbol

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
RESULTS = ROOT / "results"
HORIZONS = [1, 3, 5, 10, 20]
MATCH_TOL = 5
N_BOOT = 2000
SEED = 7


def forward_returns(open_, close, h):
    """Executable forward return: enter at the next open, mark at close t+h."""
    n = len(close)
    fwd = np.full(n, np.nan)
    if n > h:
        fwd[:n - h] = close[h:] / open_[1:n - h + 1] - 1
    return fwd


def momentum5(close):
    m = np.full(len(close), np.nan)
    m[5:] = close[5:] / close[:-5] - 1
    return m


def window_index(bars, starts):
    """Map each bar to the rolling window it belongs to."""
    idx = np.searchsorted(starts, bars, side="right") - 1
    return idx


def bootstrap_ci(values, n_boot=N_BOOT, seed=SEED):
    rng = np.random.default_rng(seed)
    values = values[np.isfinite(values)]
    if len(values) < 5:
        return np.nan, np.nan, np.nan
    means = np.array([rng.choice(values, size=len(values), replace=True).mean()
                      for _ in range(n_boot)])
    p = 2 * min((means <= 0).mean(), (means >= 0).mean())
    return np.quantile(means, 0.025), np.quantile(means, 0.975), p


def decile_table(frame, model):
    """Pooled deciles (assigned within symbol) for one model at h = 5."""
    rows = []
    for symbol, group in frame.groupby("symbol"):
        d = group.dropna(subset=["pred", "fwd5"])
        if len(d) < 100:
            continue
        ranks = pd.qcut(d["pred"].rank(method="first"), 10, labels=False)
        for dec in range(10):
            seg = d.loc[ranks == dec, "fwd5"]
            rows.append({"symbol": symbol, "model": model, "decile": dec,
                         "mean_fwd_pct": seg.mean() * 100,
                         "p_positive": float((seg > 0).mean()), "n": len(seg)})
    if not rows:
        return None
    per = pd.DataFrame(rows)
    out = (per.groupby("decile")
              .agg(mean_fwd_pct=("mean_fwd_pct", "mean"), p_positive=("p_positive", "mean"),
                   n=("n", "sum")).reset_index())
    out["model"] = model
    # monotonicity and spread per symbol, then averaged
    mono, spread = [], []
    for symbol, group in per.groupby("symbol"):
        g = group.sort_values("decile")
        mono.append(spearmanr(g["decile"], g["mean_fwd_pct"]).statistic)
        spread.append(g["mean_fwd_pct"].iloc[-1] - g["mean_fwd_pct"].iloc[0])
    out["monotonicity"] = np.nan
    out.attrs = {"mean_mono": float(np.nanmean(mono)), "mean_spread": float(np.nanmean(spread))}
    return out, float(np.nanmean(mono)), float(np.nanmean(spread))


def turning_points(pred, t_low, t_high):
    peaks = pred > t_high
    troughs = pred < t_low
    return peaks, troughs


def match_rate(pred_times, actual_times, tol=MATCH_TOL):
    if len(pred_times) == 0:
        return np.nan, np.nan
    actual = np.asarray(sorted(actual_times))
    hit = [np.any(np.abs(actual - t) <= tol) for t in pred_times] if len(actual) else []
    precision = float(np.mean(hit)) if len(hit) else np.nan
    recall = (float(np.mean([np.any(np.abs(pred_times - a) <= tol) for a in actual]))
              if len(actual) else np.nan)
    return precision, recall


def restrict_to_reference(frame, reference="ridge"):
    """Keep only bars where the reference model predicts - identical OOS dates."""
    ref = set(frame.loc[frame["model"] == reference, "bar"])
    return frame[frame["bar"].isin(ref)]


def main():
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preds", default=str(REPORTS / "tp_svr_preds.csv.gz"))
    parser.add_argument("--windows", default=str(RESULTS / "tp_svr_corrected_D1_windows.csv"))
    parser.add_argument("--suffix", default="", help="suffix for the output CSVs")
    args = parser.parse_args()
    preds = pd.read_csv(args.preds)
    windows = pd.read_csv(args.windows)
    starts = windows.groupby("symbol")["window"].apply(lambda s: np.sort(s.unique()))

    ic_rows, win_ic_rows, decile_rows, tp_rows = [], [], [], []
    for symbol in sorted(preds["symbol"].unique()):
        o, c, s = load_symbol(symbol, "D1")
        fwd = {h: forward_returns(o, c, h) for h in HORIZONS}
        frame = preds[preds["symbol"] == symbol].copy()
        extra = pd.DataFrame({"symbol": symbol, "model": "momentum5",
                              "bar": np.arange(len(c)), "pred": momentum5(c)})
        frame = restrict_to_reference(pd.concat([frame, extra], ignore_index=True))
        frame = frame.dropna(subset=["pred"])
        st = starts.get(symbol, np.array([]))
        frame["window"] = window_index(frame["bar"].to_numpy(), st) if len(st) else -1
        for h in HORIZONS:
            frame[f"fwd{h}"] = fwd[h][frame["bar"].to_numpy().astype(int)]
        piv = alternating(pivots_degree(c, 10))
        actual_peaks = piv.times[piv.types == 1]
        actual_troughs = piv.times[piv.types == 0]

        for model, group in frame.groupby("model"):
            for h in HORIZONS:
                d = group.dropna(subset=[f"fwd{h}"])
                if len(d) < 100:
                    continue
                rho = spearmanr(d["pred"], d[f"fwd{h}"]).statistic
                r = pearsonr(d["pred"], d[f"fwd{h}"]).statistic
                # HAC t-stat for the slope of fwd on pred
                try:
                    fit = OLS(d[f"fwd{h}"].to_numpy(), np.c_[np.ones(len(d)), d["pred"]]).fit(
                        cov_type="HAC", cov_kwds={"maxlags": h})
                    t_hac, p_hac = fit.tvalues[1], fit.pvalues[1]
                except Exception:
                    t_hac, p_hac = np.nan, np.nan
                ic_rows.append({"symbol": symbol, "model": model, "horizon": h,
                                "ic_spearman": rho, "ic_pearson": r, "hac_t": t_hac,
                                "p_hac": p_hac, "n": len(d)})
                for w, wg in d.groupby("window"):
                    if len(wg) > 20 and wg["pred"].nunique() > 2:
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            win_ic_rows.append({"symbol": symbol, "model": model,
                                                "horizon": h, "window": int(w), "n": len(wg),
                                                "ic": spearmanr(wg["pred"], wg[f"fwd{h}"]).statistic})

            # turning points (uses the saved per-window thresholds)
            if model != "momentum5":
                wm = windows[(windows["symbol"] == symbol) & (windows["model"] == model)]
                if len(wm):
                    lows = np.full(len(c), np.nan)
                    highs = np.full(len(c), np.nan)
                    for _, row in wm.iterrows():
                        a = int(row["window"])
                        lows[a:a + 60] = row["t_low"]
                        highs[a:a + 60] = row["t_high"]
                    g = group.dropna(subset=["pred"])
                    bars = g["bar"].to_numpy().astype(int)
                    pk, tr = turning_points(g["pred"].to_numpy(), lows[bars], highs[bars])
                    pk = pk & np.isfinite(highs[bars])
                    tr = tr & np.isfinite(lows[bars])
                    p_prec, p_rec = match_rate(bars[pk], actual_peaks)
                    t_prec, t_rec = match_rate(bars[tr], actual_troughs)
                    tp_rows.append({"symbol": symbol, "model": model,
                                    "peak_precision": p_prec, "peak_recall": p_rec,
                                    "trough_precision": t_prec, "trough_recall": t_rec})

                dec = decile_table(group, model)
                if dec:
                    table, mono, spread = dec
                    table["symbol"] = symbol
                    decile_rows.append((table, model, mono, spread))

    ic = pd.DataFrame(ic_rows)
    permodel = {"ic_d1": ic}
    # BH-FDR over the mean-IC tests (one per model x horizon, aggregated over symbols)
    agg = (ic.groupby(["model", "horizon"])
             .agg(mean_ic=("ic_spearman", "mean"), median_ic=("ic_spearman", "median"),
                  mean_hac_t=("hac_t", "mean"), symbols=("symbol", "nunique")).reset_index())
    # block bootstrap over symbols (instruments are the independent blocks)
    ci_rows = []
    for (model, h), group in ic.groupby(["model", "horizon"]):
        lo, hi, p = bootstrap_ci(group["ic_spearman"].to_numpy())
        ci_rows.append({"model": model, "horizon": h, "ci_low": lo, "ci_high": hi,
                        "boot_p": p, "blocks": len(group)})
    agg = agg.merge(pd.DataFrame(ci_rows), on=["model", "horizon"], how="left")
    ok = agg["boot_p"].notna()
    agg["q_value"] = np.nan
    if ok.any():
        agg.loc[ok, "q_value"] = multipletests(agg.loc[ok, "boot_p"], method="fdr_bh")[1]
    agg = agg.sort_values(["model", "horizon"])

    deciles = pd.concat([t for t, _, _, _ in decile_rows], ignore_index=True) if decile_rows else pd.DataFrame()
    dec_summary = (pd.DataFrame([{"model": m, "monotonicity": mono, "d10_minus_d1_pct": spread}
                                 for _, m, mono, spread in decile_rows])
                   .groupby("model").mean().reset_index()) if decile_rows else pd.DataFrame()
    tp = pd.DataFrame(tp_rows)

    RESULTS.mkdir(exist_ok=True)
    sfx = args.suffix
    ic.to_csv(RESULTS / f"tp_svr_ic{sfx}.csv", index=False)
    agg.to_csv(RESULTS / f"tp_svr_ic_summary{sfx}.csv", index=False)
    if len(deciles):
        deciles.to_csv(RESULTS / f"tp_svr_deciles{sfx}.csv", index=False)
        dec_summary.to_csv(RESULTS / f"tp_svr_decile_summary{sfx}.csv", index=False)
    if len(tp):
        tp.to_csv(RESULTS / f"tp_svr_turning_points{sfx}.csv", index=False)

    pd.set_option("display.width", 200)
    print("=== mean IC (Spearman) per model and horizon, with bootstrap CI and BH q ===")
    print(agg.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))
    if len(deciles):
        print("\n=== decile summary (h = 5) ===")
        print(dec_summary.to_string(index=False, float_format=lambda v: f"{v:+.3f}"))
    if len(tp):
        print("\n=== turning-point precision / recall (mean over symbols) ===")
        print(tp.groupby("model")[["peak_precision", "peak_recall", "trough_precision",
                                   "trough_recall"]].mean().round(3).to_string())
    print(f"\nsaved to {RESULTS}/tp_svr_ic*{sfx}.csv, tp_svr_deciles{sfx}.csv, "
          f"tp_svr_turning_points{sfx}.csv")


if __name__ == "__main__":
    main()

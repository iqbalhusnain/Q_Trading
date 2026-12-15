"""Diagnostics for the RBF-SVR turning-point model (Phase 2).

Explains why the SVR output is nearly constant: how far apart the feature
vectors are, how peaked the RBF kernel is at the selected gamma, how many
support vectors are used, how the prediction variance compares to the target,
and whether TpRMSE rewards a constant predictor as much as the SVR.

It also compares the paper's pipeline against a small variant: features
standardized using *training data only*, with gamma='scale'.

Uses the windows already selected by tp_svr_replication.py - no new
hyper-parameter search.

Usage:
    python scripts/svr_diagnostics.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.svm import SVR

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tp_svr_replication import (MODEL_FEATURES, RESULTS_DIR, best_thresholds,
                                features, labels_at, load_symbol, rolling_windows,
                                tp_rmse)
from tp_oscillator import pivot_args
from argparse import Namespace

SYMBOLS = ["EURUSD", "GBPJPY", "USDCHF", "XAUUSD"]
N_WINDOWS = 12


def main():
    args = Namespace(window=8, pivot="degree", k=10, gamma=0.02, lookahead=6,
                     n_train=504, n_valid=60, n_test=60, max_windows=None)
    extra = pivot_args(args.pivot, args)
    windows = pd.read_csv(RESULTS_DIR / "tp_svr_corrected_v2_D1_windows.csv")
    rows = []
    for symbol in SYMBOLS:
        o, c, s = load_symbol(symbol, "D1")
        feats = {kind: features(c, args.window, kind) for kind in ("prices", "fourier", "both")}
        all_windows = rolling_windows(len(c), args)
        picked = [all_windows[i] for i in np.linspace(0, len(all_windows) - 1, N_WINDOWS).astype(int)]
        wm = windows[windows["symbol"] == symbol]
        for (tr_s, va_s, te_s, te_e) in picked:
            tr, va = slice(tr_s, va_s), slice(va_s, te_s)
            train_labels, valid_labels = (labels_at(c, va_s, args.pivot, extra)[tr],
                                          labels_at(c, te_s, args.pivot, extra)[va])
            m_tr, m_va = ~np.isnan(train_labels), ~np.isnan(valid_labels)
            if m_tr.sum() < 50 or m_va.sum() < 5:
                continue
            X = feats["both"][tr][m_tr]
            y = train_labels[m_tr]
            Xv = feats["both"][va][m_va]
            yv = valid_labels[m_va]

            # 1-3: geometry of the training features
            pair = np.sqrt(np.maximum(((X[:, None, :] - X[None, :, :]) ** 2).sum(-1), 0))
            iu = np.triu_indices(len(X), 1)
            dist = pair[iu]
            kernel = {g: np.exp(-g * dist ** 2) for g in (100.0, 1.0, 1e-4)}
            scales = X.std(0)

            # selected paper model for this window
            sel = wm[(wm["window"] == te_s) & (wm["model"] == "svr_both")]
            if sel.empty:
                continue
            sel = sel.iloc[0]
            svr = SVR(kernel="rbf", C=sel["p_C"], gamma=sel["p_gamma"],
                      epsilon=sel["p_epsilon"]).fit(X, y)
            pred_va = svr.predict(Xv)
            pred_tr = svr.predict(X)
            const = np.full(len(yv), y.mean())
            _, _, err_svr, _ = best_thresholds(yv, pred_va)
            _, _, err_const, _ = best_thresholds(yv, const)
            _, _, err_oracle, _ = best_thresholds(yv, yv)  # perfect prediction

            # standardized variant: scaling from training data only, gamma='scale'
            mu, sd = X.mean(0), X.std(0)
            sd[sd == 0] = 1
            Xs, Xvs = (X - mu) / sd, (Xv - mu) / sd
            alt = SVR(kernel="rbf", C=1.0, gamma="scale", epsilon=0.05).fit(Xs, y)
            pred_alt = alt.predict(Xvs)
            _, _, err_alt, _ = best_thresholds(yv, pred_alt)

            rows.append({
                "symbol": symbol, "window": te_s,
                "median_pair_dist": float(np.median(dist)),
                "kernel_sim_g100": float(np.median(kernel[100.0])),
                "kernel_sim_g1": float(np.median(kernel[1.0])),
                "kernel_sim_g1e4": float(np.median(kernel[1e-4])),
                "frac_sim_below_1e-3_g100": float(np.mean(kernel[100.0] < 1e-3)),
                "feature_std_min": float(scales.min()), "feature_std_max": float(scales.max()),
                "sv_fraction": float(svr.support_.size / len(X)),
                "var_label_train": float(np.var(y)),
                "var_pred_train": float(np.var(pred_tr)),
                "var_pred_valid": float(np.var(pred_va)),
                "var_label_valid": float(np.var(yv)),
                "tp_rmse_svr": err_svr, "tp_rmse_const": err_const,
                "tp_rmse_oracle": err_oracle, "tp_rmse_standardized": err_alt,
                "gamma_selected": sel["p_gamma"], "C_selected": sel["p_C"],
            })
    out = pd.DataFrame(rows)
    RESULTS_DIR.mkdir(exist_ok=True)
    out.to_csv(RESULTS_DIR / "svr_diagnostics.csv", index=False)
    agg = out.drop(columns=["symbol", "window"]).mean()
    print(f"{len(out)} windows over {out['symbol'].nunique()} symbols\n")
    for key, value in agg.items():
        print(f"  {key:28} {value:.4f}")
    print(f"\ngamma selected across all windows: "
          f"{out['gamma_selected'].value_counts().to_dict()}")
    print(f"TpRMSE svr {agg['tp_rmse_svr']:.3f} vs constant {agg['tp_rmse_const']:.3f} "
          f"vs standardized variant {agg['tp_rmse_standardized']:.3f} "
          f"vs oracle {agg['tp_rmse_oracle']:.3f}")
    print(f"\nsaved {RESULTS_DIR / 'svr_diagnostics.csv'}")


if __name__ == "__main__":
    main()

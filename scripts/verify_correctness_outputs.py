"""Verify the v5 correctness artifacts without rerunning the research.

Checks: required files exist and are non-empty, schemas are valid, opportunity
counts reconcile, identities hold, probabilities and CIs are valid, holding
durations reconcile, and the report figures match the machine-readable outputs.
Exits non-zero on any failure.

Usage: python scripts/verify_correctness_outputs.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parents[1] / "results" / "abc_correctness_v5"
REQUIRED = ["audit_config.json", "execution_reconciliation.csv",
            "extreme_event_reconciliation.csv", "statistical_estimates_corrected.csv",
            "statistical_test_results.csv", "concentration_corrected.csv",
            "tail_metrics_corrected.csv", "decomposition_corrected.csv",
            "placebo_global_summary.csv", "placebo_stratified_summary.csv",
            "placebo_causal_summary.csv", "placebo_simulation_results.csv",
            "holding_duration_comparison.csv"]
failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


for name in REQUIRED:
    p = OUT / name
    check(p.exists() and p.stat().st_size > 0, f"missing or empty: {name}")

if not failures:
    rec = pd.read_csv(OUT / "execution_reconciliation.csv")
    check(len(rec) == 439, f"reconciliation rows {len(rec)} != 439")
    check(bool(rec["pass"].all()), "reconciliation failures present")
    for k in "ABC":
        check((rec[f"err_{k}"] <= 1e-6).all(), f"error_{k} above tolerance")

    ext = pd.read_csv(OUT / "extreme_event_reconciliation.csv")
    check(set(zip(ext["symbol"], ext["bar"])) == {("XAGUSD", 3680), ("AUDJPY", 4453),
                                                 ("XAGUSD", 3651)},
          "extreme-event set incomplete")

    est = pd.read_csv(OUT / "statistical_estimates_corrected.csv")
    check((est["ci_low"] <= est["ci_high"]).all(), "CI ordering invalid")
    check((est["boot_se"] >= 0).all(), "negative bootstrap SE")

    t = pd.read_csv(OUT / "statistical_test_results.csv")
    check(((t["p_raw"] > 0) & (t["p_raw"] <= 1)).all(), "invalid p-values")
    check(((t["q_bh"] >= t["p_raw"] - 1e-12) & (t["q_bh"] <= 1)).all(), "invalid q-values")

    conc = pd.read_csv(OUT / "concentration_corrected.csv").set_index("comparison")
    check(abs(conc.loc["B-A", "full_pp"] - 0.186694) < 5e-4, "B-A estimate mismatch")
    check(abs(conc.loc["B-A", "top3_share_pct"] - 98.794) < 0.1, "top3 share mismatch")
    check(abs(conc.loc["B-A", "mean_excl_top3_pp"] - 0.002267) < 5e-4,
          "B-A excluding top3 mismatch")
    check(abs(conc.loc["C-B", "mean_excl_top3_pp"] - (-0.010902)) < 5e-4,
          "C-B excluding top3 mismatch")

    dec = pd.read_csv(OUT / "decomposition_corrected.csv")
    check(dec["identity_error"].abs().max() < 1e-9, "decomposition identity violated")

    place = pd.read_csv(OUT / "placebo_simulation_results.csv")
    check(len(place) == 10000, f"permutations {len(place)} != 10000")

    hold = pd.read_csv(OUT / "holding_duration_comparison.csv")
    cfg = json.loads((OUT / "audit_config.json").read_text())
    actual = cfg["durations_actual"]
    check(sum(v for k, v in actual.items() if int(k) < 20) == 163,
          "actual early-exit count != 163")
    check(sum(actual.values()) == 439, "actual duration total != 439")
    check(int((hold["actual_count"] < 20).sum()) > 0 and hold["duration"].max() <= 20,
          "holding duration histogram invalid")

    caus = pd.read_csv(OUT / "placebo_causal_summary.csv")
    check(len(caus) >= 2, "causal summary incomplete")

if failures:
    print("FAIL")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print(f"PASS - {len(REQUIRED)} artifacts verified, all identities hold")

"""Independent checker for 3B paper Strategy C parity.

Compares paper engine outputs against verified reference ledgers.
Exits nonzero on mismatch.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "paper_trading_3b"
REF = ROOT / "results" / "strategy_execution_v2"


def fail(msg: str):
    print("FAIL:", msg)
    raise SystemExit(1)


def main():
    p = pd.read_csv(OUT / "paper_c_parents.csv")
    f = pd.read_csv(OUT / "paper_c_fills.csv")
    rp = pd.read_csv(REF / "c_parents.csv")
    rf = pd.read_csv(REF / "c_fills.csv")

    report = {}
    report["paper_parents"] = len(p)
    report["ref_parents"] = len(rp)
    report["paper_fills"] = len(f)
    report["ref_fills"] = len(rf)
    report["paper_flipped"] = int(p["flipped"].sum())
    report["ref_flipped"] = int(rp["flipped"].sum())
    report["paper_noflip"] = int((~p["flipped"].astype(bool)).sum())
    report["ref_noflip"] = int((~rp["flipped"].astype(bool)).sum())

    p_keys = list(zip(p.symbol, p.signal_bar.astype(int)))
    r_keys = list(zip(rp.symbol, rp.signal_bar.astype(int)))
    report["only_paper_keys"] = [list(x) for x in p_keys if x not in set(r_keys)][:20]
    report["only_ref_keys"] = [list(x) for x in r_keys if x not in set(p_keys)][:20]
    report["keys_match"] = (sorted(p_keys) == sorted(r_keys))

    m = rp.merge(p, on=["symbol", "signal_bar"], how="outer", suffixes=("_ref", "_paper"), indicator=True)
    report["merge_counts"] = {k: int(v) for k, v in m["_merge"].value_counts().to_dict().items()}
    both = m[m._merge == "both"].copy()
    checks = {}
    for col in ["entry_bar", "scheduled_exit_bar", "exit_bar"]:
        ok = (both[col + "_ref"].astype(float) == both[col + "_paper"].astype(float)).all()
        checks[col + "_exact"] = bool(ok)
    for col in ["initial_side"]:
        checks[col + "_exact"] = bool((both[col + "_ref"].astype(str) == both[col + "_paper"].astype(str)).all())
    checks["flipped_exact"] = bool((both["flipped_ref"].astype(bool) == both["flipped_paper"].astype(bool)).all())

    both["ret_diff_pp"] = (both["return_pct_paper"].astype(float) - both["return_pct_ref"].astype(float)).abs()
    checks["max_return_diff_pp"] = float(both["ret_diff_pp"].max()) if len(both) else None
    checks["return_within_1e-8pp"] = bool((both["ret_diff_pp"] <= 1e-8).all()) if len(both) else False

    flipped = both[both["flipped_ref"].astype(bool) == True].copy()
    if len(flipped):
        for col in ["repeat_bar", "flip_execution_bar"]:
            checks[f"flipped_{col}_exact"] = bool((flipped[col + "_ref"].astype(float) == flipped[col + "_paper"].astype(float)).all())
        for col in ["post_close_equity", "momentum_sizing_price"]:
            diff = (flipped[col + "_ref"].astype(float) - flipped[col + "_paper"].astype(float)).abs()
            checks[f"flipped_{col}_max_abs_diff"] = float(diff.max())

    # fill checks
    def fill_key(df):
        return list(zip(df.symbol, df.signal_bar.astype(int), df.leg.astype(str), df.bar.astype(int), df.side.astype(str)))
    fk_p = fill_key(f)
    fk_r = fill_key(rf)
    report["fill_keys_match"] = (sorted(fk_p) == sorted(fk_r))
    report["only_paper_fills"] = len([k for k in fk_p if k not in set(fk_r)])
    report["only_ref_fills"] = len([k for k in fk_r if k not in set(fk_p)])

    fm = rf.merge(f, on=["symbol", "signal_bar", "leg", "bar", "side"], how="outer", suffixes=("_ref", "_paper"), indicator=True)
    fb = fm[fm._merge == "both"].copy()
    fill_num = {}
    for col in ["qty", "price", "equity_after", "cash_after"]:
        if col + "_ref" in fb and col + "_paper" in fb:
            fill_num[col + "_max_abs_diff"] = float((fb[col + "_ref"].astype(float) - fb[col + "_paper"].astype(float)).abs().max())
    report["fill_numeric"] = fill_num

    required_bools = [
        checks.get("entry_bar_exact"), checks.get("scheduled_exit_bar_exact"), checks.get("exit_bar_exact"),
        checks.get("initial_side_exact"), checks.get("flipped_exact"), checks.get("return_within_1e-8pp"),
        report["keys_match"], report["fill_keys_match"],
    ]
    overall = (
        all(x is True for x in required_bools)
        and report["paper_parents"] == 439
        and report["paper_flipped"] == 163
        and report["paper_noflip"] == 276
        and report["paper_fills"] == 1204
        and report["only_paper_fills"] == 0
        and report["only_ref_fills"] == 0
    )
    report["checks"] = checks
    report["overall_pass"] = overall

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "paper_c_parity_report.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps({k: v for k, v in report.items() if k != "checks"}, indent=2, default=str))
    print("checks:", json.dumps(checks, indent=2, default=str))
    if not overall:
        fail("parity mismatch")
    print("PASS")


if __name__ == "__main__":
    main()

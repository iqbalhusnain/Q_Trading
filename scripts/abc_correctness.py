"""Correctness audit of the ABC research outputs (Assignment 1).

Produces, under results/abc_correctness_v5/:
  * execution_reconciliation.csv - every one of the 439 matched opportunities
    for A, B and C, production vs an independent reference engine;
  * extreme_event_reconciliation.csv - the three named extreme observations;
  * statistical_estimates_corrected.csv / statistical_test_results.csv -
    observed point estimates (not bootstrap means), cluster-bootstrap bias,
    standard error and CIs, and null-centered hypothesis tests with BH;
  * concentration_corrected.csv;
  * placebo_{global,stratified,causal}_summary.csv and
    placebo_simulation_results.csv / holding_duration_comparison.csv -
    the corrected randomized-exit benchmarks (the legacy placebo is kept only
    as a labelled regression fixture in tests);

The independent reference engine is intentionally separate from production
code: it recalculates returns directly from raw OHLC and spreads.

Usage:
    python scripts/abc_correctness.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mr_alpha import load_all

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv"
EVENTS = ROOT / "results" / "entry_sequence_v1" / "events_corrected.csv"
OUT = ROOT / "results" / "abc_correctness_v5"
SEED = 5
N_BOOT = 10000
N_PERM = 10000
TOL = 1e-6  # percentage points


# ---------------------------------------------------------------------------
# Independent reference engine (no production code reused)
# ---------------------------------------------------------------------------

def reference_leg(open_, spread, start, end, direction):
    """Net return of one position. Buys pay the ask, sells receive the bid."""
    if direction > 0:
        entry = open_[start] + spread[start]
        return open_[end] / entry - 1
    entry = open_[start]
    exit_ = open_[end] + spread[end]
    return (entry - exit_) / entry


def reference_strategy(data, symbol, bar, repeat_bar, direction):
    """A, B, C independently, in fractions."""
    d = data[symbol]
    o, sp = d["open"], d["spread"]
    entry_bar, exit_bar = bar + 1, bar + 21
    if exit_bar >= len(o):
        return np.nan, np.nan, np.nan
    rev = -direction
    a = reference_leg(o, sp, entry_bar, exit_bar, rev)
    if np.isnan(repeat_bar):
        return a, a, a
    rb = int(repeat_bar)
    b = reference_leg(o, sp, entry_bar, rb + 1, rev)
    mom = reference_leg(o, sp, rb + 1, exit_bar, direction)
    c = (1 + b) * (1 + mom) - 1
    return a, b, c


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def observed_estimate(df, col_a, col_b, weighting):
    diff = df[col_a] - df[col_b]
    if weighting == "event":
        return diff.mean()
    return diff.groupby(df["symbol"]).mean().mean()


def cluster_bootstrap(df, col_a, col_b, weighting, n_boot=N_BOOT, seed=SEED):
    rng = np.random.default_rng(seed)
    diff = (df[col_a] - df[col_b]).to_numpy()
    groups = list((df.assign(d=diff).groupby("symbol")["d"].apply(np.asarray)))
    stats = np.empty(n_boot)
    for i in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        if weighting == "event":
            vals = np.concatenate([groups[j] for j in pick])
            stats[i] = vals.mean()
        else:
            stats[i] = np.mean([groups[j].mean() for j in pick])
    return stats


def summarize_bootstrap(stats, observed):
    lo, hi = np.quantile(stats, [0.025, 0.975])
    null = stats - observed
    p = (np.abs(null) >= abs(observed)).mean()
    p = (1 + (np.abs(null) >= abs(observed)).sum()) / (1 + len(stats))
    return {"observed": observed, "boot_mean": stats.mean(),
            "bootstrap_bias": stats.mean() - observed, "boot_se": stats.std(ddof=1),
            "ci_low": lo, "ci_high": hi, "p_two_sided": p,
            "n_boot": len(stats), "seed": SEED}


def bh(pvals):
    from statsmodels.stats.multitest import multipletests
    p = np.asarray(pvals, float)
    q = np.full(len(p), np.nan)
    ok = np.isfinite(p)
    if ok.any():
        q[ok] = multipletests(p[ok], method="fdr_bh")[1]
    return q


def tail_metrics(r):
    r = np.asarray(r, float)
    r = r[np.isfinite(r)]
    q05, q01 = np.quantile(r, 0.05), np.quantile(r, 0.01)
    tail95, tail99 = r[r <= q05], r[r <= q01]
    return {"n": len(r), "mean": r.mean(), "median": np.median(r), "win": (r > 0).mean() * 100,
            "worst": r.min(), "es95": tail95.mean(), "es99": tail99.mean(),
            "n_tail95": len(tail95), "n_tail99": len(tail99)}


# ---------------------------------------------------------------------------
# Corrected randomized-exit benchmarks
# ---------------------------------------------------------------------------

def exit_matrix(data, df, direction):
    """Net reversal return for duration 1..20 bars after each signal."""
    M = np.full((len(df), 20), np.nan)
    for i, row in enumerate(df.itertuples()):
        d = data[row.symbol]
        o, sp = d["open"], d["spread"]
        for dur in range(1, 21):
            ex = row.bar + 1 + dur
            if ex < len(o):
                M[i, dur - 1] = reference_leg(o, sp, row.bar + 1, ex, -direction[i])
    return M


def perm_stats(returns):
    m = tail_metrics(returns)
    return {"mean": m["mean"], "median": m["median"], "win": m["win"],
            "es95": m["es95"], "es99": m["es99"], "worst": m["worst"]}


def run_placebos(data, df, direction):
    durations = np.where(df["repeat_bar"].notna(),
                         np.where(df["repeat_bar"].notna(),
                                  (df["repeat_bar"] - df["bar"]).astype(float), 20.0), 20.0)
    durations = np.clip(np.nan_to_num(durations, nan=20.0), 1, 20).astype(int)
    M = exit_matrix(data, df, direction)
    rng = np.random.default_rng(SEED)

    def stats_of(dur):
        return M[np.arange(len(df)), dur - 1]

    actual = stats_of(durations)
    rows, dist = {}, []
    for rep in range(N_PERM):
        perm = rng.permutation(durations)
        st = perm_stats(stats_of(perm))
        st["rep"] = rep
        dist.append(st)
    dist = pd.DataFrame(dist)
    rows["global"] = dist

    # stratified: permute within instruments
    strat = []
    groups = [g.index.to_numpy() for _, g in df.groupby("symbol") if len(g) > 1]
    for rep in range(N_PERM):
        perm = durations.copy()
        for idx in groups:
            perm[idx] = rng.permutation(durations[idx])
        st = perm_stats(stats_of(perm))
        st["rep"] = rep
        strat.append(st)
    rows["stratified"] = pd.DataFrame(strat)

    # causal: expanding history, only resolved prior opportunities
    entry_dates = [data[r.symbol]["dates"].iloc[r.bar + 1] for r in df.itertuples()]
    exit_dates = [data[r.symbol]["dates"].iloc[min(r.bar + 21, len(data[r.symbol]["dates"]) - 1)]
                  for r in df.itertuples()]
    order = np.argsort(entry_dates)
    resolved = sorted(zip(exit_dates, durations), key=lambda x: x[0])
    causal_dur = np.full(len(df), 20, dtype=int)
    eligible = np.zeros(len(df), bool)
    for pos in order:
        cutoff = entry_dates[pos]
        prior = [dur for (ex, dur) in resolved if ex < cutoff]
        if len(prior) >= 50:
            eligible[pos] = True
            p_exit = np.mean([p < 20 for p in prior])
            if rng.random() < p_exit:
                early = [p for p in prior if p < 20]
                causal_dur[pos] = int(rng.choice(early))
    actual_B = df["B_early_exit_pct"].to_numpy()
    causal_ret = stats_of(causal_dur)
    rows["causal"] = None
    causal_cmp = pd.DataFrame([
        {"metric": "mean", "actual_B": actual_B[eligible].mean(),
         "causal_placebo": np.nanmean(causal_ret[eligible]) * 100},
        {"metric": "es95", "actual_B": tail_metrics(actual_B[eligible])["es95"],
         "causal_placebo": tail_metrics(causal_ret[eligible])["es95"] * 100}])
    causal_info = {"eligible": int(eligible.sum()), "excluded_warmup": int((~eligible).sum()),
                   "early_exit_prob": float(np.mean(causal_dur[eligible] < 20)),
                   "min_history": 50}

    actual_stats = perm_stats(actual)
    summary = []
    for name, dist in rows.items():
        if dist is None:
            continue
        for metric in ("mean", "es95", "win"):
            vals = dist[metric].to_numpy()
            a = actual_stats[metric]
            better = vals >= a if metric != "es95" else vals >= a
            p_one = (1 + (better).sum()) / (1 + len(vals))
            p_two = (1 + (np.abs(vals - vals.mean()) >= abs(a - vals.mean())).sum()) / (1 + len(vals))
            summary.append({"benchmark": name, "metric": metric, "actual_B": a,
                            "placebo_mean": vals.mean(), "placebo_median": np.median(vals),
                            "placebo_sd": vals.std(ddof=1),
                            "p2_5": np.quantile(vals, 0.025), "p5": np.quantile(vals, 0.05),
                            "p95": np.quantile(vals, 0.95), "p97_5": np.quantile(vals, 0.975),
                            "actual_percentile": (vals <= a).mean() * 100,
                            "p_one_sided": p_one, "p_two_sided": p_two,
                            "n_sim": len(vals)})
    summary = pd.DataFrame(summary)
    hold_cmp = pd.DataFrame([
        {"duration": d, "actual_count": int((durations == d).sum()),
         "permuted_mean_count": float(np.mean([(rng.permutation(durations) == d).sum() for _ in range(200)]))}
        for d in range(1, 21)])
    return rows["global"], rows["stratified"], summary, hold_cmp, causal_cmp, causal_info, durations


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(SRC)
    events = pd.read_csv(EVENTS)
    sign = events.set_index(["symbol", "bar"])["z"].apply(np.sign)
    df["direction"] = [sign.get((s, b), np.nan) for s, b in zip(df["symbol"], df["bar"])]
    assert df["direction"].notna().all()
    data = load_all()

    # --- full reconciliation ------------------------------------------------
    rec = []
    for row in df.itertuples():
        a, b, c = reference_strategy(data, row.symbol, row.bar, row.repeat_bar, row.direction)
        rec.append({"symbol": row.symbol, "bar": row.bar, "repeat_bar": row.repeat_bar,
                    "direction": row.direction,
                    "prod_A": row.A_hold_pct, "ref_A": a * 100,
                    "prod_B": row.B_early_exit_pct, "ref_B": b * 100,
                    "prod_C": row.C_flip_pct, "ref_C": c * 100})
    rec = pd.DataFrame(rec)
    for k in "ABC":
        rec[f"err_{k}"] = (rec[f"prod_{k}"] - rec[f"ref_{k}"]).abs()
    rec["pass"] = rec[["err_A", "err_B", "err_C"]].max(axis=1) <= TOL
    rec.to_csv(OUT / "execution_reconciliation.csv", index=False)
    max_err = rec[["err_A", "err_B", "err_C"]].max().max()
    print(f"reconciliation: {len(rec)} positions x 3 strategies, max |error| = {max_err:.2e} pp, "
          f"failures = {(~rec['pass']).sum()}")

    extreme = rec[rec.apply(lambda r: (r["symbol"], r["bar"]) in
                            {("XAGUSD", 3680), ("AUDJPY", 4453), ("XAGUSD", 3651)}, axis=1)]
    extreme.to_csv(OUT / "extreme_event_reconciliation.csv", index=False)

    # --- corrected statistics ----------------------------------------------
    est_rows, test_rows = [], []
    cols = {"A": "A_hold_pct", "B": "B_early_exit_pct", "C": "C_flip_pct"}
    for a, b in [("B", "A"), ("C", "A"), ("C", "B")]:
        for w in ("event", "equal_instrument"):
            obs = observed_estimate(df, cols[a], cols[b], w)
            boots = cluster_bootstrap(df, cols[a], cols[b], w)
            summary = summarize_bootstrap(boots, obs)
            est_rows.append({"comparison": f"{a}-{b}", "weighting": w, **summary,
                            "opportunities": len(df), "instruments": df["symbol"].nunique()})
            test_rows.append({"comparison": f"{a}-{b}", "weighting": w,
                              "p_raw": summary["p_two_sided"]})
    est = pd.DataFrame(est_rows)
    tests = pd.DataFrame(test_rows)
    tests["q_bh"] = bh(tests["p_raw"])
    est.to_csv(OUT / "statistical_estimates_corrected.csv", index=False)
    tests.to_csv(OUT / "statistical_test_results.csv", index=False)

    # --- concentration ------------------------------------------------------
    conc = []
    for a, b in [("B", "A"), ("C", "A"), ("C", "B")]:
        diff = df[cols[a]] - df[cols[b]]
        top3 = diff.nlargest(3)
        conc.append({"comparison": f"{a}-{b}", "full_pp": diff.mean(),
                     "top1_share_pct": diff.nlargest(1).sum() / diff.sum() * 100,
                     "top3_share_pct": top3.sum() / diff.sum() * 100,
                     "top5_share_pct": diff.nlargest(5).sum() / diff.sum() * 100,
                     "mean_excl_top3_pp": diff.drop(top3.index).mean(),
                     "mean_excl_top5_pp": diff.drop(diff.nlargest(5).index).mean()})
    conc = pd.DataFrame(conc)
    conc.to_csv(OUT / "concentration_corrected.csv", index=False)

    # --- tail metrics -------------------------------------------------------
    tail = pd.DataFrame([{"strategy": n, **tail_metrics(df[c])}
                         for n, c in [("A", "A_hold_pct"), ("B", "B_early_exit_pct"),
                                      ("C", "C_flip_pct")]])
    tail.to_csv(OUT / "tail_metrics_corrected.csv", index=False)

    # --- decomposition identity --------------------------------------------
    dec = df[df["repeat_bar"].notna()].copy()
    mom = ((1 + dec["C_flip_pct"] / 100) / (1 + dec["B_early_exit_pct"] / 100) - 1) * 100
    ident = pd.DataFrame({"symbol": dec["symbol"], "bar": dec["bar"],
                          "repeat_bar": dec["repeat_bar"],
                          "A": dec["A_hold_pct"], "B": dec["B_early_exit_pct"],
                          "C": dec["C_flip_pct"], "momentum_leg": mom,
                          "C_minus_B": dec["C_flip_pct"] - dec["B_early_exit_pct"],
                          "B_minus_A": dec["B_early_exit_pct"] - dec["A_hold_pct"],
                          "identity_error": (dec["C_flip_pct"]
                          - ((1 + dec["B_early_exit_pct"] / 100) * (1 + mom / 100) - 1) * 100)})
    ident.to_csv(OUT / "decomposition_corrected.csv", index=False)
    non_trig = df[df["repeat_bar"].isna()]
    assert np.allclose(non_trig["A_hold_pct"], non_trig["B_early_exit_pct"]) and \
        np.allclose(non_trig["A_hold_pct"], non_trig["C_flip_pct"])

    # --- corrected placebos -------------------------------------------------
    gdist, sdist, psum, hold_cmp, causal_cmp, causal_info, durations = run_placebos(
        data, df, df["direction"].to_numpy())
    gdist.to_csv(OUT / "placebo_simulation_results.csv", index=False)
    sdist.to_csv(OUT / "placebo_stratified_summary.csv", index=False)
    psum.to_csv(OUT / "placebo_global_summary.csv", index=False)
    hold_cmp.to_csv(OUT / "holding_duration_comparison.csv", index=False)
    causal_cmp.to_csv(OUT / "placebo_causal_summary.csv", index=False)

    config = {"seed": SEED, "n_boot": N_BOOT, "n_perm": N_PERM, "tolerance_pp": TOL,
              "source": str(SRC.relative_to(ROOT)), "causal": causal_info,
              "durations_actual": {int(k): int(v) for k, v in pd.Series(durations).value_counts().sort_index().items()}}
    (OUT / "audit_config.json").write_text(json.dumps(config, indent=2))

    pd.set_option("display.width", 220)
    print("\n=== extreme-event reconciliation ===")
    print(extreme.round(4).to_string(index=False))
    print("\n=== corrected estimates ===")
    print(est.round(4).to_string(index=False))
    print("\n=== corrected tests ===")
    print(tests.round(4).to_string(index=False))
    print("\n=== concentration ===")
    print(conc.round(3).to_string(index=False))
    print("\n=== corrected placebo summary (mean / ES95) ===")
    print(psum[psum["metric"].isin(["mean", "es95"])].round(3).to_string(index=False))
    print("\n=== causal benchmark (eligible sample only) ===")
    print(causal_cmp.round(3).to_string(index=False), "\n", causal_info)
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()

"""Final A/B/C research cycle on the matched strong/high opportunities.

Builds on the committed matched-opportunity table (439 accepted positions,
`results/entry_sequence_v1/matched_opportunities.csv`) and produces:
  * strategy statistics for A (hold), B (early exit), C (flip);
  * event-weighted AND equal-instrument-weighted paired estimates with
    matching instrument-cluster bootstrap CIs;
  * influence analysis (exclusions, winsorization, subperiods);
  * the extreme-event audit for the three named observations;
  * return decomposition for triggered positions;
  * tail-risk metrics (ES 95/99, worst 5 % average);
  * a randomized-exit placebo matching B's exit-frequency.

Everything is written to results/abc_final_v1/ as machine-readable CSVs and
the printed tables are generated from those files, never transcribed.

Usage:
    python scripts/abc_final.py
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
OUT = ROOT / "results" / "abc_final_v1"
SEED = 21
N_BOOT = 10000


def cluster_bootstrap_event_weighted(frame, col_a, col_b, n_boot=N_BOOT, seed=SEED):
    """Resample whole instruments; ratio of aggregate diff to aggregate count."""
    rng = np.random.default_rng(seed)
    groups = [g for _, g in frame.groupby("symbol")]
    stats = np.empty(n_boot)
    for b in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        diff = sum((groups[j][col_a] - groups[j][col_b]).sum() for j in pick)
        count = sum(len(groups[j]) for j in pick)
        stats[b] = diff / count
    return stats


def cluster_bootstrap_equal_instrument(frame, col_a, col_b, n_boot=N_BOOT, seed=SEED):
    """Resample instruments; average of per-instrument mean differences."""
    rng = np.random.default_rng(seed)
    per = (frame[col_a] - frame[col_b]).groupby(frame["symbol"]).mean().to_numpy()
    stats = np.empty(n_boot)
    for b in range(n_boot):
        stats[b] = rng.choice(per, len(per)).mean()
    return stats


def ci(stats, level=0.95):
    lo, hi = np.quantile(stats, [(1 - level) / 2, 1 - (1 - level) / 2])
    p = 2 * min((stats <= 0).mean(), (stats >= 0).mean())
    return float(stats.mean()), float(lo), float(hi), float(p)


def tail_stats(returns):
    r = np.asarray(returns, float)
    r = r[np.isfinite(r)]
    es95 = r[r <= np.quantile(r, 0.05)].mean()
    es99 = r[r <= np.quantile(r, 0.01)].mean()
    worst5 = np.sort(r)[:max(1, int(round(0.05 * len(r))))].mean()
    return {"trades": len(r), "mean": r.mean(), "median": np.median(r),
            "worst": r.min(), "best": r.max(), "es95": es95, "es99": es99,
            "worst5_mean": worst5,
            "win_rate": (r > 0).mean() * 100,
            "skew": float(pd.Series(r).skew()),
            "kurtosis": float(pd.Series(r).kurtosis())}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(SRC)
    df["triggered"] = df["repeat_bar"].notna()
    df["B-A"] = df["B_early_exit_pct"] - df["A_hold_pct"]
    df["C-A"] = df["C_flip_pct"] - df["A_hold_pct"]
    df["C-B"] = df["C_flip_pct"] - df["B_early_exit_pct"]

    # --- strategy statistics -------------------------------------------------
    stats = pd.DataFrame([{"strategy": name, **tail_stats(df[col])}
                          for name, col in [("A_hold", "A_hold_pct"),
                                            ("B_early_exit", "B_early_exit_pct"),
                                            ("C_flip", "C_flip_pct")]])
    stats.to_csv(OUT / "strategy_stats.csv", index=False)

    # --- paired estimates, both weightings ------------------------------------
    pairs = []
    for a, b in [("B", "A"), ("C", "A"), ("C", "B")]:
        col_a = {"A": "A_hold_pct", "B": "B_early_exit_pct", "C": "C_flip_pct"}[a]
        col_b = {"A": "A_hold_pct", "B": "B_early_exit_pct"}[b]
        for name, fn in [("event_weighted", cluster_bootstrap_event_weighted),
                         ("equal_instrument", cluster_bootstrap_equal_instrument)]:
            mean, lo, hi, p = ci(fn(df, col_a, col_b))
            pairs.append({"comparison": f"{a}-{b}", "weighting": name,
                          "estimate_pct_pts": mean, "ci_low": lo, "ci_high": hi,
                          "p_value": p})
    pairs = pd.DataFrame(pairs)
    pairs.to_csv(OUT / "paired_estimates.csv", index=False)

    # --- influence analysis ---------------------------------------------------
    infl = []
    for comp in ("B-A", "C-A", "C-B"):
        base = df[comp].mean()
        scenarios = {"all": df}
        scenarios["excl_XAGUSD"] = df[df["symbol"] != "XAGUSD"]
        scenarios["excl_metals"] = df[~df["symbol"].isin(["XAGUSD", "XAUUSD"])]
        for k in (1, 3, 5, 10):
            top = df.drop(df[comp].nlargest(k).index)
            scenarios[f"drop_top{k}"] = top
        for k in (5,):
            sym = df.drop(df[comp].nlargest(k).index.union(df[comp].nsmallest(k).index))
            scenarios[f"drop_top{k}_and_bottom{k}"] = sym
        wins = df[comp].clip(df[comp].quantile(0.01), df[comp].quantile(0.99))
        scenarios["winsor_1_99"] = df.assign(**{comp: wins})
        for lo in (0, 20, 40):
            scenarios[f"opportunities_{lo}-{lo+20}"] = df.iloc[lo * 439 // 100:(lo + 20) * 439 // 100]
        for name, sub in scenarios.items():
            infl.append({"comparison": comp, "scenario": name,
                         "opportunities": len(sub), "mean_pct": sub[comp].mean(),
                         "change_vs_all": sub[comp].mean() - base})
    infl = pd.DataFrame(infl)
    infl.to_csv(OUT / "influence.csv", index=False)

    # concentration of each comparison's total
    conc = []
    for comp in ("B-A", "C-A", "C-B"):
        total = df[comp].sum()
        top3 = df[comp].nlargest(3).sum()
        conc.append({"comparison": comp, "total_pp": total, "top3_pp": top3,
                     "top3_share_pct": top3 / total * 100 if total else np.nan,
                     "positive_share_pct": df[comp].clip(lower=0).sum() / abs(total) * 100 if total else np.nan})
    conc = pd.DataFrame(conc)
    conc.to_csv(OUT / "concentration.csv", index=False)

    # --- extreme-event audit --------------------------------------------------
    data = load_all()
    audit = []
    for symbol, bar in [("XAGUSD", 3680), ("AUDJPY", 4453), ("XAGUSD", 3651)]:
        row = df[(df["symbol"] == symbol) & (df["bar"] == bar)]
        d = data[symbol]
        lo = max(bar - 3, 0)
        ohlc = pd.DataFrame({"date": d["dates"].iloc[lo:bar + 25].dt.date,
                             "open": d["open"][lo:bar + 25],
                             "high": d["high"][lo:bar + 25],
                             "low": d["low"][lo:bar + 25],
                             "close": d["close"][lo:bar + 25],
                             "spread": d["spread"][lo:bar + 25]})
        rec = {"symbol": symbol, "signal_bar": bar,
               "signal_date": str(d["dates"].iloc[bar].date()),
               "found": not row.empty}
        if not row.empty:
            r = row.iloc[0]
            rec.update({"repeat_bar": r["repeat_bar"],
                        "A_pct": r["A_hold_pct"], "B_pct": r["B_early_exit_pct"],
                        "C_pct": r["C_flip_pct"], "B_minus_A": r["B-A"]})
            # independent recalculation from raw bars
            b = int(r["bar"])
            entry = d["open"][b + 1] + d["spread"][b + 1]
            exit_ = d["open"][b + 21]
            rec["recomputed_A_pct"] = (exit_ / entry - 1) * 100
            if pd.notna(r["repeat_bar"]):
                rb = int(r["repeat_bar"])
                rec["recomputed_B_pct"] = (d["open"][rb + 1] / entry - 1) * 100
                mom = (d["open"][b + 21] / d["open"][rb + 1]) - 1  # long momentum after high extreme
                rec["recomputed_C_pct"] = ((1 + rec["recomputed_B_pct"] / 100) * (1 + mom) - 1) * 100
        audit.append(rec)
        ohlc.to_csv(OUT / f"extreme_{symbol}_{bar}.csv", index=False)
    audit = pd.DataFrame(audit)
    audit.to_csv(OUT / "extreme_event_audit.csv", index=False)

    # --- decomposition of triggered positions --------------------------------
    trig = df[df["triggered"]].copy()
    decomp = pd.DataFrame({
        "symbol": trig["symbol"], "bar": trig["bar"], "repeat_bar": trig["repeat_bar"],
        "days_to_repeat": trig["days_to_repeat"],
        "entry_to_repeat_pct": trig["B_early_exit_pct"],
        "remaining_hold_pct": trig["A_hold_pct"] - trig["B_early_exit_pct"],
        "early_exit_gain_pct": trig["B-A"],
        "momentum_leg_pct": ((1 + trig["C_flip_pct"] / 100) / (1 + trig["B_early_exit_pct"] / 100) - 1) * 100,
        "flip_gain_vs_B_pct": trig["C-B"],
        "final_after_flip_pct": trig["C_flip_pct"]})
    decomp.to_csv(OUT / "decomposition.csv", index=False)
    dec_sum = decomp[["entry_to_repeat_pct", "remaining_hold_pct", "early_exit_gain_pct",
                      "momentum_leg_pct", "flip_gain_vs_B_pct"]].agg(
        ["mean", "median"]).T
    dec_sum["n"] = len(decomp)
    dec_sum.to_csv(OUT / "decomposition_summary.csv")

    # --- randomized-exit placebo ---------------------------------------------
    rng = np.random.default_rng(SEED)
    ev = pd.read_csv(ROOT / "results" / "entry_sequence_v1" / "events_corrected.csv")
    sign = ev.set_index(["symbol", "bar"])["z"].apply(np.sign)
    repeat_positions = df[df["triggered"]]
    hold_lengths = (repeat_positions["days_to_repeat"] - 1).astype(int).to_numpy()
    placebo = []
    for _ in range(1000):
        rets = df["A_hold_pct"].to_numpy().copy()
        for idx, held in zip(repeat_positions.index, hold_lengths):
            row = df.loc[idx]
            d = data[row["symbol"]]
            b = int(row["bar"])
            ex = b + 1 + int(rng.integers(1, max(held, 1) + 1))
            z_sign = sign.get((row["symbol"], b), np.nan)
            if not np.isfinite(z_sign):
                continue
            rev = -np.sign(z_sign)
            if rev > 0:
                ret = d["open"][ex] / (d["open"][b + 1] + d["spread"][b + 1]) - 1
            else:
                ret = (d["open"][b + 1] - (d["open"][ex] + d["spread"][ex])) / d["open"][b + 1]
            rets[df.index.get_loc(idx)] = ret * 100
        placebo.append({"mean_pct": rets.mean(), "es95": tail_stats(rets)["es95"]})
    placebo = pd.DataFrame(placebo)
    actual_mean = df["B_early_exit_pct"].mean()
    actual_es = tail_stats(df["B_early_exit_pct"])["es95"]
    placebo_summary = pd.DataFrame([{
        "metric": "mean_pct", "actual_B": actual_mean,
        "placebo_mean": placebo["mean_pct"].mean(),
        "placebo_p05": placebo["mean_pct"].quantile(0.05),
        "placebo_p95": placebo["mean_pct"].quantile(0.95),
        "percentile_of_actual": (placebo["mean_pct"] <= actual_mean).mean() * 100},
        {"metric": "es95", "actual_B": actual_es,
         "placebo_mean": placebo["es95"].mean(),
         "placebo_p05": placebo["es95"].quantile(0.05),
         "placebo_p95": placebo["es95"].quantile(0.95),
         "percentile_of_actual": (placebo["es95"] <= actual_es).mean() * 100}])
    placebo_summary.to_csv(OUT / "randomized_exit_placebo.csv", index=False)

    config = {"seed": SEED, "n_boot": N_BOOT, "source": str(SRC.relative_to(ROOT)),
              "opportunities": len(df), "triggered": int(df["triggered"].sum())}
    (OUT / "config.json").write_text(json.dumps(config, indent=2))

    pd.set_option("display.width", 220)
    print("=== strategy statistics (matched opportunities, %) ===")
    print(stats.round(3).to_string(index=False))
    print("\n=== paired estimates with matching CIs ===")
    print(pairs.round(4).to_string(index=False))
    print("\n=== influence (selected) ===")
    show = infl[infl["scenario"].isin(["all", "excl_XAGUSD", "excl_metals", "drop_top1",
                                       "drop_top3", "drop_top5", "drop_top10",
                                       "drop_top5_and_bottom5", "winsor_1_99"])]
    print(show.pivot(index="scenario", columns="comparison",
                     values="mean_pct").round(3).to_string())
    print("\n=== concentration ===")
    print(conc.round(2).to_string(index=False))
    print("\n=== extreme-event audit ===")
    print(audit.round(3).to_string(index=False))
    print("\n=== decomposition summary (triggered positions) ===")
    print(dec_sum.round(3).to_string())
    print("\n=== randomized-exit placebo (1,000 draws) ===")
    print(placebo_summary.round(3).to_string(index=False))
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()

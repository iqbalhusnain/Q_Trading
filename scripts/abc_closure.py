"""Correctness closure v5.1: 10,000 causal randomized-exit simulations and the
extreme-event sensitivity scenarios (Objectives 2 and 5).

Production assignment functions are exported for the regression tests:
  build_durations, permute_global, permute_stratified, causal_history,
  causal_assignments.

The strictly causal benchmark estimates, for every opportunity, the early-exit
probability and duration distribution from opportunities fully *resolved*
(scheduled exit before the current entry, by calendar timestamp) - never from
the recipient's own future. 10,000 independent simulations are generated with
a dedicated random stream so the global/stratified sequences are unaffected.

Outputs go to results/abc_correctness_v5_1/.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from abc_correctness import exit_matrix, reference_leg, tail_metrics
from mr_alpha import load_all

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "abc_correctness_v5_1"
SRC = ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv"
EVENTS = ROOT / "results" / "entry_sequence_v1" / "events_corrected.csv"
N_SIM = 10000
SEED_GLOBAL, SEED_STRAT, SEED_CAUSAL = 5, 6, 7
MIN_HISTORY = 50


# --- production assignment functions -----------------------------------------

def build_durations(df):
    """Actual Strategy-B holding durations in bars (163 early + 276 full)."""
    dur = np.where(df["repeat_bar"].notna(), df["repeat_bar"] - df["bar"], 20.0)
    dur = np.nan_to_num(dur, nan=20.0).astype(int)
    if (dur < 1).any() or (dur > 20).any():
        raise ValueError("invalid holding duration")
    return dur


def permute_global(durations, rng):
    """Full permutation of the duration multiset across every opportunity."""
    return rng.permutation(np.asarray(durations))


def permute_stratified(durations, groups, rng):
    """Permutation within each instrument group; single-observation groups stay."""
    out = np.asarray(durations).copy()
    for idx in groups:
        if len(idx) > 1:
            out[idx] = rng.permutation(out[idx])
    return out


def causal_history(df, data):
    """Chronological eligibility per opportunity.

    A prior opportunity may inform the current one only if its *scheduled*
    exit timestamp is strictly before the current entry timestamp (calendar
    time across instruments). Scheduled exits are read from the instrument's
    actual date series length - never from the number of dictionary fields.
    """
    entry, sched, signal = [], [], []
    for i, r in enumerate(df.itertuples()):
        dates = data[r.symbol]["dates"]
        n = len(dates)
        if r.bar + 21 >= n:
            raise ValueError(f"opportunity {i} ({r.symbol} bar {r.bar}) has no "
                             "complete holding period - excluded explicitly")
        signal.append(dates.iloc[r.bar])
        entry.append(dates.iloc[r.bar + 1])
        sched.append(dates.iloc[r.bar + 21])
    entry, sched = np.array(entry), np.array(sched)
    assert (np.array(signal) < entry).all() and (entry < sched).all()

    durations = build_durations(df)
    order = np.argsort(entry, kind="stable")
    resolved = []  # (scheduled exit, duration) of already resolved opportunities
    elig = []
    hist = np.zeros(len(df), int)          # per-opportunity arrays, indexed by ID
    unres = np.zeros(len(df), int)
    latest = np.full(len(df), np.datetime64("NaT"), dtype="datetime64[ns]")
    for pos in order:
        prior_exits = [ex for (ex, _) in resolved if ex < entry[pos]]
        hist[pos] = len(prior_exits)
        unres[pos] = len(resolved) - len(prior_exits)
        if prior_exits:
            latest[pos] = max(prior_exits)
        elig.append((pos, np.asarray([d for (ex, d) in resolved if ex < entry[pos]])))
        resolved.append((sched[pos], int(durations[pos])))
    stamps = pd.DataFrame({"opportunity": np.arange(len(df)),
                           "symbol": df["symbol"].to_numpy(),
                           "signal_bar": df["bar"].to_numpy(),
                           "signal_ts": signal, "entry_ts": entry, "scheduled_exit_ts": sched,
                           "eligible_history": hist,
                           "unresolved_excluded": unres,
                           "latest_eligible_exit_ts": pd.to_datetime(latest),
                           "eligible": hist >= MIN_HISTORY})
    # explicit ID-based invariants (no implicit alignment)
    assert (pd.to_datetime(stamps["signal_ts"]) < pd.to_datetime(stamps["entry_ts"])).all()
    assert (pd.to_datetime(stamps["entry_ts"]) < pd.to_datetime(stamps["scheduled_exit_ts"])).all()
    ok = stamps["latest_eligible_exit_ts"].notna()
    assert (stamps.loc[ok, "latest_eligible_exit_ts"]
            < stamps.loc[ok, "entry_ts"]).all(), "latest eligible exit must precede entry"
    return elig, stamps


def causal_assignments(elig, n_opportunities, n_sim, seed, hold_bars=20):
    """Vectorized causal duration assignments (rows = simulations).

    Every opportunity starts at the full hold duration. Only an independently
    generated randomized early-exit decision - with probability and duration
    distribution estimated from opportunities fully resolved before the
    current entry - can overwrite it. The recipient's own realized duration is
    never consulted.
    """
    rng = np.random.default_rng(seed)
    assign = np.full((n_sim, n_opportunities), hold_bars, dtype=np.int16)
    prob_rows = []
    for pos, prior in elig:
        if len(prior) < MIN_HISTORY:
            continue
        early = prior[prior < hold_bars]
        p = len(early) / len(prior)
        prob_rows.append({"opportunity": pos, "history": len(prior),
                          "p_early": p, "early_durations": len(early)})
        decide = rng.random(n_sim) < p
        if decide.any() and len(early):
            assign[decide, pos] = rng.choice(early, size=int(decide.sum()))
    return assign, pd.DataFrame(prob_rows)


# --- simulation statistics ----------------------------------------------------

def simulate(M, assignments):
    rows = []
    for assign in assignments:
        r = M[np.arange(M.shape[0]), assign - 1]
        m = tail_metrics(r)
        rows.append({"mean": m["mean"], "median": m["median"], "win": m["win"],
                     "es95": m["es95"], "es99": m["es99"], "worst": m["worst"],
                     "avg_duration": assign.mean(), "early_exits": int((assign < 20).sum()),
                     "pos_bars": int(assign.sum())})
    return pd.DataFrame(rows)


def percentile_summary(actual, dist, metric, benchmark):
    vals = dist[metric].to_numpy()
    a = actual[metric]
    better = vals >= a  # for ES (negative) "greater" is already better
    p_one = (1 + better.sum()) / (1 + len(vals))
    p_two = (1 + (np.abs(vals - vals.mean()) >= abs(a - vals.mean())).sum()) / (1 + len(vals))
    return {"benchmark": benchmark, "metric": metric, "actual_B": a,
            "placebo_mean": vals.mean(), "placebo_median": np.median(vals),
            "placebo_sd": vals.std(ddof=1),
            "p2_5": np.quantile(vals, 0.025), "p5": np.quantile(vals, 0.05),
            "p95": np.quantile(vals, 0.95), "p97_5": np.quantile(vals, 0.975),
            "actual_percentile": (vals <= a).mean() * 100,
            "p_one_sided": p_one, "p_two_sided": p_two, "n_sim": len(vals)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(SRC)
    events = pd.read_csv(EVENTS)
    sign = events.set_index(["symbol", "bar"])["z"].apply(np.sign)
    df["direction"] = [sign.get((s, b), np.nan) for s, b in zip(df["symbol"], df["bar"])]
    data = load_all()
    M = exit_matrix(data, df, df["direction"].to_numpy())
    durations = build_durations(df)
    groups = [g.index.to_numpy() for _, g in df.groupby("symbol")]
    actual_arr = M[np.arange(len(df)), durations - 1]
    actual = tail_metrics(actual_arr)

    # global and stratified: 10,000 permutation assignments each
    rng = np.random.default_rng(SEED_GLOBAL)
    G = simulate(M, [permute_global(durations, rng) for _ in range(N_SIM)])
    rng = np.random.default_rng(SEED_STRAT)
    S = simulate(M, [permute_stratified(durations, groups, rng) for _ in range(N_SIM)])
    G.to_csv(OUT / "global_simulations.csv.gz", index=False, compression="gzip")
    S.to_csv(OUT / "stratified_simulations.csv.gz", index=False, compression="gzip")

    # strictly causal: 10,000 simulations
    elig, stamps = causal_history(df, data)
    stamps.to_csv(OUT / "opportunity_timestamps.csv", index=False)
    assign, probs = causal_assignments(elig, len(df), N_SIM, SEED_CAUSAL)
    probs.to_csv(OUT / "causal_probability_history.csv", index=False)
    eligible = np.array(sorted(p for p, pr in elig if len(pr) >= MIN_HISTORY))
    C = simulate(M[eligible], assign[:, eligible])   # identical scored sample
    C.to_csv(OUT / "causal_simulations.csv.gz", index=False, compression="gzip")
    causal_actual = tail_metrics(actual_arr[eligible])
    abc = df.iloc[eligible][["A_hold_pct", "B_early_exit_pct", "C_flip_pct"]]
    abc_metrics = pd.DataFrame([{"strategy": s, "mean": abc[s].mean(),
                                 "median": abc[s].median(), "worst": abc[s].min(),
                                 "es95": tail_metrics(abc[s])["es95"]}
                                for s in abc.columns])
    abc_metrics.to_csv(OUT / "actual_eligible_strategy_metrics.csv", index=False)
    df.iloc[eligible][["symbol", "bar", "repeat_bar"]].assign(
        entry_ts=stamps.sort_values("opportunity").iloc[eligible]["entry_ts"].to_numpy()
    ).to_csv(OUT / "actual_eligible_opportunities.csv", index=False)

    summary = pd.DataFrame([
        percentile_summary(actual, G, "mean", "global"),
        percentile_summary(actual, G, "es95", "global"),
        percentile_summary(actual, S, "mean", "stratified"),
        percentile_summary(actual, S, "es95", "stratified"),
        percentile_summary(causal_actual, C, "mean", "causal"),
        percentile_summary(causal_actual, C, "es95", "causal")])
    summary.to_csv(OUT / "placebo_summary.csv", index=False)

    # --- Objective 5: sensitivity scenarios (global benchmark) ---------------
    diff = (df["B_early_exit_pct"] - df["A_hold_pct"]).to_numpy()
    rank = np.argsort(-diff)
    scenarios = {
        "S0_full": np.ones(len(df), bool),
        "S1_drop_top1": ~np.isin(np.arange(len(df)), rank[:1]),
        "S2_drop_top3": ~np.isin(np.arange(len(df)), rank[:3]),
        "S3_drop_top5": ~np.isin(np.arange(len(df)), rank[:5]),
        "S4_symmetric5": ~np.isin(np.arange(len(df)),
                                 np.r_[rank[:5], np.argsort(diff)[:5]]),
        "S5_drop_XAGUSD": (df["symbol"] != "XAGUSD").to_numpy(),
        "S6_drop_metals": (~df["symbol"].isin(["XAGUSD", "XAUUSD"])).to_numpy(),
    }
    sens = []
    for name, mask in scenarios.items():
        sub = df[mask].reset_index(drop=True)
        sub_M = M[mask]
        sub_dur = build_durations(sub)
        sub_actual = tail_metrics(sub_M[np.arange(len(sub)), sub_dur - 1])
        rng = np.random.default_rng(SEED_GLOBAL)
        reps = np.empty(2000)
        for r in range(2000):
            a = permute_global(sub_dur, rng)
            reps[r] = sub_M[np.arange(len(sub)), a - 1].mean()
        sens.append({"scenario": name, "opportunities": len(sub),
                     "excluded": len(df) - len(sub),
                     "triggered": int(sub["repeat_bar"].notna().sum()),
                     "actual_B_mean": sub_actual["mean"], "actual_B_es95": sub_actual["es95"],
                     "B_minus_A": (sub["B_early_exit_pct"] - sub["A_hold_pct"]).mean(),
                     "placebo_mean": reps.mean(),
                     "percentile": (reps <= sub_actual["mean"]).mean() * 100,
                     "p_one_sided": (1 + (reps >= sub_actual["mean"]).sum()) / (1 + len(reps))})
    sens = pd.DataFrame(sens)
    sens.to_csv(OUT / "sensitivity_scenario_summary.csv", index=False)

    config = {"n_sim": N_SIM, "seeds": {"global": SEED_GLOBAL, "stratified": SEED_STRAT,
                                        "causal": SEED_CAUSAL},
              "min_history": MIN_HISTORY,
              "eligible_causal": len(eligible),
              "warmup_excluded": len(df) - len(eligible),
              "durations": {int(k): int(v) for k, v in pd.Series(durations).value_counts().sort_index().items()}}
    (OUT / "audit_config.json").write_text(json.dumps(config, indent=2))

    pd.set_option("display.width", 200)
    print("=== actual B ===")
    print(pd.Series(actual).round(4).to_dict())
    print("\n=== placebo summary ===")
    print(summary[["benchmark", "metric", "actual_B", "placebo_mean", "placebo_sd",
                   "p2_5", "p97_5", "actual_percentile", "p_one_sided"]]
          .round(4).to_string(index=False))
    print("\n=== causal eligible sample ===")
    print(causal_actual, "| eligible", len(eligible), "| warm-up", len(df) - len(eligible))
    print("\n=== sensitivity (2,000 permutations each) ===")
    print(sens.round(3).to_string(index=False))
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()

"""Entry-sequence study: first vs repeated +-2 crossings (Phases 3-5).

Reproduces the independent non-overlapping analysis, then redoes it with the
corrected cost engine (spread at the execution bar: entry for longs, exit for
shorts), classifies every crossing by its position in a cluster, and evaluates
the controlled strategy families A-L on the same events.

Two non-overlap variants are kept separate:
  V1 (within regime): lockout applied after the regime filter - a conditional
     statistic;
  V2 (across regimes): lockout applied to all crossings first - the executable
     strategy.

Outputs go to results/entry_sequence_v1/.

Usage:
    python scripts/entry_sequence.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import skew

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mr_alpha import causal_percentile, load_all
from regime_alpha import tercile

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "entry_sequence_v1"
HOLD = 20
ENTRY_Z = 2.0
SEED = 13


def crossings(d):
    """Crossing bars and extreme signs (sign of z: -1 low extreme, +1 high extreme)."""
    z = d["z"]
    bars, signs = [], []
    for i in range(1, len(z)):
        if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
            if z[i - 1] > -ENTRY_Z >= z[i]:
                bars.append(i)
                signs.append(-1)
            elif z[i - 1] < ENTRY_Z <= z[i]:
                bars.append(i)
                signs.append(1)
    return np.asarray(bars), np.asarray(signs)


def event_return(d, bar, sign, hold=HOLD):
    """Gross and net reversal/continuation returns of one crossing (%)."""
    o, sp = d["open"], d["spread"]
    if bar + 1 + hold >= len(o) or o[bar + 1] <= 0:
        return (np.nan,) * 4
    entry, exit_ = o[bar + 1], o[bar + 1 + hold]
    gross = exit_ / entry - 1
    # buys pay the ask: long reversal (sign<0) at entry, short reversal (sign>0) at exit
    cost = sp[bar + 1] / entry if sign < 0 else sp[bar + 1 + hold] / entry
    return gross * 100, cost * 100, (-sign * gross - cost) * 100, (sign * gross - cost) * 100


def select_nonoverlap(frame, gap=HOLD):
    keep = []
    for _, g in frame.sort_values(["symbol", "bar"]).groupby("symbol"):
        last = -10 ** 9
        for idx, row in g.iterrows():
            if row["bar"] - last >= gap:
                keep.append(idx)
                last = row["bar"]
    return frame.loc[keep]


# ---------------------------------------------------------------------------
# Phase 3: reproduction (original events.csv) and corrected engine
# ---------------------------------------------------------------------------

def reproduce_original(path):
    ev = pd.read_csv(path)
    rows = []
    no_all = select_nonoverlap(ev)
    for (tr, vt), name in [((2, 2), "strong_high"), ((2, 1), "strong_medium")]:
        sub = ev[(ev["er_t"] == tr) & (ev["vol_t"] == vt)]
        v1 = select_nonoverlap(sub)
        v2 = no_all[(no_all["er_t"] == tr) & (no_all["vol_t"] == vt)]
        ov = sub.drop(v1.index)
        rows.append({"regime": name, "variant": "V1_within_regime", "events": len(sub),
                     "selected": len(v1), "mean_pct": v1["reversal_pct"].mean(),
                     "median_pct": v1["reversal_pct"].median(),
                     "win_pct": (v1["reversal_pct"] > 0).mean() * 100,
                     "instruments_positive": int((v1.groupby("symbol")["reversal_pct"].mean() > 0).sum()),
                     "instruments": int(v1["symbol"].nunique()),
                     "double_spread_mean_pct": (v1["reversal_pct"] - v1["net_cost_pct"]).mean(),
                     "overlap_n": len(ov), "overlap_rev_pct": ov["reversal_pct"].mean(),
                     "overlap_cont_pct": ov["continuation_pct"].mean(),
                     "overlap_rev_win_pct": (ov["reversal_pct"] > 0).mean() * 100})
        rows.append({"regime": name, "variant": "V2_across_regimes", "events": len(sub),
                     "selected": len(v2), "mean_pct": v2["reversal_pct"].mean(),
                     "median_pct": v2["reversal_pct"].median(),
                     "win_pct": (v2["reversal_pct"] > 0).mean() * 100,
                     "instruments_positive": int((v2.groupby("symbol")["reversal_pct"].mean() > 0).sum()),
                     "instruments": int(v2["symbol"].nunique()),
                     "double_spread_mean_pct": (v2["reversal_pct"] - v2["net_cost_pct"]).mean()})
    return pd.DataFrame(rows), no_all


def build_events(data):
    rows = []
    for symbol, d in data.items():
        er_t = tercile(causal_percentile(d["er"]))
        vol_t = tercile(causal_percentile(d["vol"]))
        bars, signs = crossings(d)
        for b, sg in zip(bars, signs):
            if b + 1 + HOLD >= len(d["dates"]):
                continue  # no complete holding period
            gross, cost, rev, cont = event_return(d, b, sg)
            rows.append({"symbol": symbol, "bar": int(b),
                         "signal_date": d["dates"].iloc[b],
                         "entry_date": d["dates"].iloc[b + 1],
                         "exit_date": d["dates"].iloc[b + 1 + HOLD],
                         "extreme": "low" if sg < 0 else "high", "z": d["z"][b],
                         "er_t": er_t[b], "vol_t": vol_t[b], "tp_regime": d["regime"][b],
                         "gross_pct": gross, "cost_pct": cost,
                         "reversal_pct": rev, "continuation_pct": cont})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Phase 4: sequence classification and statistics
# ---------------------------------------------------------------------------

def classify(events):
    events = events.sort_values(["symbol", "bar"]).copy()
    seq, same, move, regime_change = [], [], [], []
    for _, g in events.groupby("symbol"):
        hist = []
        for _, row in g.iterrows():
            recent = [h for h in hist if row["bar"] - h["bar"] <= HOLD]
            seq.append(min(len(recent) + 1, 4))
            same.append(np.nan if not recent else int(np.sign(recent[-1]["z"]) == np.sign(row["z"])))
            if recent:
                move.append("continued_adverse" if abs(row["z"]) > abs(recent[-1]["z"])
                            else "partial_reversion")
            else:
                move.append("fresh")
            regime_change.append(0 if not recent else int(
                (recent[-1]["er_t"], recent[-1]["vol_t"]) != (row["er_t"], row["vol_t"])))
            hist.append(row)
    events["seq"] = seq
    events["same_dir"] = same
    events["move"] = move
    events["regime_change"] = regime_change
    return events


def cluster_stats(events):
    """Per-sequence-class statistics with valid null-centered bootstrap tests."""
    from statsmodels.stats.multitest import multipletests
    rows = []
    rng = np.random.default_rng(SEED)
    for key, g in events.groupby("seq"):
        per_inst = g.groupby("symbol")["reversal_pct"].mean().dropna()
        rev = g["reversal_pct"].dropna()
        wins, losses = rev[rev > 0], rev[rev < 0]
        if len(per_inst) >= 6:
            boots = np.array([rng.choice(per_inst.to_numpy(), len(per_inst)).mean()
                              for _ in range(2000)])
            # null-centered test: resample the *centered* instrument means
            centered = per_inst.to_numpy() - per_inst.mean()
            null = np.array([rng.choice(centered, len(centered)).mean()
                             for _ in range(2000)])
            p = (np.abs(null) >= abs(per_inst.mean())).mean()
            ci = (np.quantile(boots, 0.025), np.quantile(boots, 0.975))
        else:
            p, ci = np.nan, (np.nan, np.nan)
        rows.append({
            "seq": int(key), "events": len(g), "instruments": g["symbol"].nunique(),
            "rev_mean_pct": rev.mean(), "rev_median_pct": rev.median(),
            "cont_mean_pct": g["continuation_pct"].mean(),
            "win_pct": (rev > 0).mean() * 100,
            "avg_win_pct": wins.mean(), "avg_loss_pct": losses.mean(),
            "profit_factor": wins.sum() / -losses.sum() if losses.sum() < 0 else np.nan,
            "skew": skew(rev), "tail5_pct": rev.quantile(0.05),
            "ci_low": ci[0], "ci_high": ci[1], "p_value": p,
            "equal_instrument_mean_pct": per_inst.mean()})
    stats = pd.DataFrame(rows)
    valid = stats["p_value"].notna()
    stats["q_value"] = np.nan
    if valid.any():
        stats.loc[valid, "q_value"] = multipletests(stats.loc[valid, "p_value"],
                                                   method="fdr_bh")[1]
    first = events[events["seq"] == 1].groupby("symbol")["reversal_pct"].mean()
    rep = events[events["seq"] >= 2].groupby("symbol")["reversal_pct"].mean()
    diff = (first - rep).dropna()
    boots = np.array([rng.choice(diff.to_numpy(), len(diff)).mean() for _ in range(2000)])
    diff_row = {"comparison": "first_minus_repeated", "instruments": len(diff),
                "mean_diff_pct": diff.mean(), "ci_low": np.quantile(boots, 0.025),
                "ci_high": np.quantile(boots, 0.975),
                "p_boot": 2 * min((boots <= 0).mean(), (boots >= 0).mean())}
    return stats, diff_row


# ---------------------------------------------------------------------------
# Phase 5: controlled families
# ---------------------------------------------------------------------------

def families(data, events, seed=SEED):
    ev = events.dropna(subset=["reversal_pct"]).copy()
    ev["bar"] = ev["bar"].astype(int)
    rng = np.random.default_rng(seed)
    out = []

    def record(name, frame, col, note=""):
        frame = frame.dropna(subset=[col])
        if frame.empty:
            out.append({"family": name, "events": 0, "mean_net_pct": np.nan, "note": note})
            return
        per = frame.groupby("symbol")[col].mean()
        k = len(per)
        t = per.mean() / (per.std(ddof=1) / math.sqrt(k)) if k > 2 and per.std() > 0 else np.nan
        out.append({"family": name, "events": len(frame), "instruments": k,
                    "mean_net_pct": frame[col].mean(), "median_net_pct": frame[col].median(),
                    "win_pct": (frame[col] > 0).mean() * 100,
                    "equal_instr_mean_pct": per.mean(), "cross_instr_t": t,
                    "instruments_positive": int((per > 0).sum()), "note": note})

    v2 = select_nonoverlap(ev)
    record("A_uncond_nonoverlap_rev", v2, "reversal_pct")
    record("B_uncond_nonoverlap_mom", v2, "continuation_pct")

    def regime(tr, vt):
        return select_nonoverlap(ev[(ev["er_t"] == tr) & (ev["vol_t"] == vt)])

    c22 = regime(2, 2)
    record("C_first_rev_strong_high", c22, "reversal_pct")
    record("D_first_rev_strong_med", regime(2, 1), "reversal_pct")
    # one common chronological lockout for the combined strong/medium+high set
    record("E_first_rev_strong_med_or_high",
           select_nonoverlap(pd.concat([c22, regime(2, 1)]).sort_values(
               ["symbol", "bar"])), "reversal_pct")

    rep_same = ev[(ev["seq"] >= 2) & (ev["same_dir"] == 1)]
    record("F_mom_repeated_same_dir", rep_same, "continuation_pct")
    record("G_mom_second_same_dir", rep_same[rep_same["seq"] == 2], "continuation_pct")
    record("H_mom_third_plus_same_dir", rep_same[rep_same["seq"] >= 3], "continuation_pct")

    record("K_first_rev_cooldown", v2, "reversal_pct", note="same as A by construction")

    # L: randomized entries in the same regime cells, matched count and direction mix
    if len(c22):
        dirs = c22["extreme"].map({"low": 1, "high": -1}).to_numpy()
        pools = {}
        for symbol, d in data.items():
            er_t = tercile(causal_percentile(d["er"]))
            vol_t = tercile(causal_percentile(d["vol"]))
            pool = np.flatnonzero((er_t == 2) & (vol_t == 2))
            pools[symbol] = pool[(pool + 1 + HOLD) < len(d["open"])]
        total_pool = sum(len(v) for v in pools.values())
        placebo_means = []
        for _ in range(200):
            rets = []
            for symbol, d in data.items():
                pool = pools[symbol]
                if not len(pool):
                    continue
                k = max(1, int(round(len(c22) * len(pool) / total_pool)))
                for b in rng.choice(pool, min(k, len(pool)), replace=False):
                    sg = rng.choice(dirs)
                    entry, exit_ = d["open"][b + 1], d["open"][b + 1 + HOLD]
                    gross = exit_ / entry - 1
                    cost = d["spread"][b + 1] / entry if sg == 1 else d["spread"][b + 1 + HOLD] / entry
                    rets.append((-sg * gross - cost) * 100)
            if rets:
                placebo_means.append(np.mean(rets))
        record("L_randomized_placebo", pd.DataFrame({"symbol": "placebo",
                                                     "ret": placebo_means}), "ret",
               note=f"distribution of 200 placebo means; C mean "
                    f"{c22['reversal_pct'].mean():+.3f}% is at the "
                    f"{(np.asarray(placebo_means) >= c22['reversal_pct'].mean()).mean()*100:.0f}th percentile")

    fam = pd.DataFrame(out)
    from statsmodels.stats.multitest import multipletests
    from scipy.stats import t as t_dist
    fam["p_value"] = [2 * (1 - t_dist.cdf(abs(t), max(int(n) - 1, 1))) if np.isfinite(t) and np.isfinite(n) else np.nan
                      for t, n in zip(fam.get("cross_instr_t", pd.Series(index=fam.index, dtype=float)),
                                      fam.get("instruments", pd.Series(index=fam.index, dtype=float)))]
    valid = fam["p_value"].notna()
    fam["q_value"] = np.nan
    if valid.any():
        fam.loc[valid, "q_value"] = multipletests(fam.loc[valid, "p_value"], method="fdr_bh")[1]
    return fam


def momentum_populations(events):
    """The four repeated-crossing populations of the independent review (gross)."""
    ev = events.copy()
    ev["sign"] = np.where(ev["extreme"] == "high", 1, -1)
    ev["gross_cont"] = ev["sign"] * ev["gross_pct"]
    sub = ev[(ev["er_t"] == 2) & (ev["vol_t"] == 2)]
    no = select_nonoverlap(sub)

    rep_all = []
    for _, g in ev.groupby("symbol"):
        hist = []
        for idx, row in g.iterrows():
            recent = [h for h in hist if row["bar"] - h["bar"] <= HOLD]
            if recent and np.sign(recent[-1]["z"]) == np.sign(row["z"]):
                rep_all.append(idx)
            hist.append(row)
    rep_all = ev.loc[rep_all]

    blocked = sub.drop(no.index)
    ov = []
    for idx, row in blocked.iterrows():
        prior = no[(no["symbol"] == row["symbol"]) & (no["bar"] < row["bar"])]
        if len(prior) and prior.iloc[-1]["sign"] == row["sign"]:
            ov.append(idx)
    ov = blocked.loc[ov]

    first = []
    for _, row in no.iterrows():
        later = sub[(sub["symbol"] == row["symbol"]) & (sub["bar"] > row["bar"])
                    & (sub["bar"] < row["bar"] + HOLD) & (sub["sign"] == row["sign"])]
        if len(later):
            first.append(later.iloc[0].name)
    first = ev.loc[first]
    rest = rep_all.drop(ov.index, errors="ignore")  # documented decomposition: total - overlaps
    rows = [{"population": name, "events": len(fr), "gross_momentum_pct": fr["gross_cont"].mean()}
            for name, fr in [("all repeated same-dir", rep_all),
                             ("strong/high overlapping", ov),
                             ("first repeat per position", first),
                             ("remaining (total minus overlaps)", rest)]]
    return pd.DataFrame(rows), no


def matched_opportunities(data, events):
    """Framework 1: every accepted strong/high position drives all strategies A-E."""
    positions = select_nonoverlap(events[(events["er_t"] == 2) & (events["vol_t"] == 2)])
    rows = []
    for _, row in positions.iterrows():
        d = data[row["symbol"]]
        o, sp = d["open"], d["spread"]
        b = int(row["bar"])
        entry_bar, exit_bar = b + 1, b + 1 + HOLD
        if exit_bar >= len(o):
            continue
        sign = -1 if row["extreme"] == "low" else 1   # z extreme sign

        def leg(start, end, direction):
            if direction > 0:  # buy at ask, sell at bid
                return o[end] / (o[start] + sp[start]) - 1
            return (o[start] - (o[end] + sp[end])) / o[start]  # sell bid, cover ask

        later = events[(events["symbol"] == row["symbol"]) & (events["bar"] > b)
                       & (events["bar"] < b + HOLD)  # strictly before the scheduled exit
                       & (events["er_t"] == 2) & (events["vol_t"] == 2)
                       & (np.sign(events["z"]) == np.sign(row["z"]))]
        rep_bar = int(later["bar"].min()) if len(later) else None
        rev = -sign
        r_hold = leg(entry_bar, exit_bar, rev)
        if rep_bar is not None:
            rep_exec = rep_bar + 1
            r_exit = leg(entry_bar, rep_exec, rev)
            r_mom = leg(rep_exec, exit_bar, sign)
            r_flip = (1 + r_exit) * (1 + r_mom) - 1
            r_half = 0.5 * (1 + r_exit) + 0.5 * (1 + r_hold) - 1
        else:
            r_exit, r_mom, r_flip, r_half = r_hold, 0.0, r_hold, r_hold
        rows.append({"symbol": row["symbol"], "bar": b, "repeat_bar": rep_bar,
                     "days_to_repeat": (rep_bar - b) if rep_bar is not None else np.nan,
                     "A_hold_pct": r_hold * 100, "B_early_exit_pct": r_exit * 100,
                     "C_flip_pct": r_flip * 100, "D_pure_mom_pct": r_mom * 100,
                     "E_half_derisk_pct": r_half * 100})
    out = pd.DataFrame(rows)
    rng = np.random.default_rng(SEED)
    comps = [("B-A", "B_early_exit_pct", "A_hold_pct"), ("C-A", "C_flip_pct", "A_hold_pct"),
             ("C-B", "C_flip_pct", "B_early_exit_pct"), ("D-0", "D_pure_mom_pct", None),
             ("E-A", "E_half_derisk_pct", "A_hold_pct")]
    summ = []
    for name, col, base in comps:
        per = out.copy()
        per["diff"] = per[col] - (per[base] if base else 0.0)
        inst = per.groupby("symbol")["diff"].mean()
        boots = np.array([rng.choice(inst.to_numpy(), len(inst)).mean() for _ in range(5000)])
        p = 2 * min((boots <= 0).mean(), (boots >= 0).mean())
        summ.append({"comparison": name, "opportunities": len(per),
                     "mean_diff_pct": per["diff"].mean(),
                     "ci_low": np.quantile(boots, 0.025),
                     "ci_high": np.quantile(boots, 0.975), "p_boot": p,
                     "instruments": len(inst)})
    summ = pd.DataFrame(summ)
    from statsmodels.stats.multitest import multipletests
    summ["q_value"] = multipletests(summ["p_boot"], method="fdr_bh")[1]
    return out, summ


def main():
    data = load_all()
    RESULTS.mkdir(parents=True, exist_ok=True)
    events_csv = ROOT / "results" / "regime_alpha_v1" / "events.csv"

    repro, _ = reproduce_original(events_csv)
    events = classify(build_events(data))
    corrected = []
    no_all = select_nonoverlap(events)
    for (tr, vt), name in [((2, 2), "strong_high"), ((2, 1), "strong_medium")]:
        sub = events[(events["er_t"] == tr) & (events["vol_t"] == vt)]
        v1 = select_nonoverlap(sub)
        v2 = no_all[(no_all["er_t"] == tr) & (no_all["vol_t"] == vt)]
        for label, sel in [("V1_within_regime", v1), ("V2_across_regimes", v2)]:
            r = sel["reversal_pct"].dropna()
            corrected.append({"regime": name, "variant": label, "selected": len(r),
                              "mean_pct": r.mean(), "median_pct": r.median(),
                              "win_pct": (r > 0).mean() * 100,
                              "instruments_positive": int((sel.groupby("symbol")["reversal_pct"].mean() > 0).sum()),
                              "double_spread_mean_pct": (r - sel["cost_pct"]).mean()})
    corrected = pd.DataFrame(corrected)

    stats, diff = cluster_stats(events)
    fam = families(data, events)
    pops, _ = momentum_populations(events)
    matched, paired = matched_opportunities(data, events)

    repro.to_csv(RESULTS / "reproduction.csv", index=False)
    events.to_csv(RESULTS / "events_corrected.csv", index=False)
    corrected.to_csv(RESULTS / "corrected_nonoverlap.csv", index=False)
    stats.to_csv(RESULTS / "sequence_stats.csv", index=False)
    fam.to_csv(RESULTS / "families.csv", index=False)
    pops.to_csv(RESULTS / "momentum_populations.csv", index=False)
    matched.to_csv(RESULTS / "matched_opportunities.csv", index=False)
    paired.to_csv(RESULTS / "paired_differences.csv", index=False)
    (RESULTS / "config.json").write_text(json.dumps(
        {"hold": HOLD, "entry_z": ENTRY_Z, "seed": SEED}, indent=2))

    pd.set_option("display.width", 220)
    print("=== Phase 3: reproduction of the independent analysis (original events.csv) ===")
    print(repro.round(3).to_string(index=False))
    print("\n=== corrected engine (spread at the execution bar) ===")
    print(corrected.round(3).to_string(index=False))
    print("\n=== sequence statistics (20-bar hold) ===")
    print(stats.round(3).to_string(index=False))
    print("\nfirst vs repeated difference:", {k: round(v, 4) if isinstance(v, float) else v
                                               for k, v in diff.items()})
    print("\n=== momentum populations (gross) ===")
    print(pops.round(3).to_string(index=False))
    print("\n=== matched opportunities: paired differences (Framework 1) ===")
    print(paired.round(3).to_string(index=False))
    print("\n=== controlled families ===")
    print(fam.round(3).to_string(index=False))
    print(f"\nsaved to {RESULTS}")


if __name__ == "__main__":
    main()

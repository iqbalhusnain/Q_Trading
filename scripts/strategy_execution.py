"""Assignment 2B: strategies A/B/C through the execution engine (Framework 1)
and over the full chronological signal history (Framework 2).

Framework 1 replays the 439 accepted V1 opportunities through
qtrading.execution.ExecutionEngine with unit starting capital and reconciles
all 1,317 A/B/C returns against results/entry_sequence_v1/matched_opportunities.csv.

Framework 2 runs each strategy independently over every eligible crossing of
each instrument's complete history. B becomes eligible again after its early
exit; C stays occupied through its momentum leg until the original scheduled
exit. Per-trade returns use the same all-in convention as the matched study.

Usage:
    python scripts/strategy_execution.py
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from mr_alpha import causal_percentile, load_all
from qtrading.execution.engine import ExecutionEngine, Order
from regime_alpha import tercile

OUT = ROOT / "results" / "strategy_execution_v1"
MATCHED = ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv"
EVENTS = ROOT / "results" / "entry_sequence_v1" / "events_corrected.csv"
HOLD = 20
TOL = 1e-8  # percentage points


def leg(o, sp, start, end, direction):
    if direction > 0:
        return o[end] / (o[start] + sp[start]) - 1
    return (o[start] - (o[end] + sp[end])) / o[start]


def f1_replay(data, matched, sign):
    """Replay every opportunity through the production engine, unit capital."""
    rows = []
    for row in matched.itertuples():
        d = data[row.symbol]
        o, sp = d["open"], d["spread"]
        b = int(row.bar)
        rb = row.repeat_bar
        s = sign[(row.symbol, b)]
        rev, mom = -s, s
        out = {}
        for name in ("A", "B", "C"):
            eng = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
            entry = b + 1
            px = o[entry] + sp[entry] if rev > 0 else o[entry]
            qty = 1.0 / px
            eng.submit(Order("o1", "XX", "buy" if rev > 0 else "sell", qty, submitted_at=0))
            eng.execute(1, o[entry], o[entry] + sp[entry])
            if name in ("B", "C") and pd.notna(rb):
                flip = int(rb) + 1
                eng.submit(Order("o2", "XX", "sell" if rev > 0 else "buy", qty, submitted_at=1))
                eng.execute(2, o[flip], o[flip] + sp[flip])
                if name == "C":
                    px2 = o[flip] + sp[flip] if mom > 0 else o[flip]
                    q2 = eng.state().equity / px2
                    eng.submit(Order("o3", "XX", "buy" if mom > 0 else "sell", q2, submitted_at=2))
                    eng.execute(3, o[flip], o[flip] + sp[flip])
            exit_bar = b + 21
            if eng.pos.quantity != 0:
                eng.submit(Order("o4", "XX", "sell" if eng.pos.quantity > 0 else "buy",
                                 abs(eng.pos.quantity), submitted_at=4))
                eng.execute(5, o[exit_bar], o[exit_bar] + sp[exit_bar])
            out[name] = (eng.state().equity - 1.0) * 100
        rows.append({"symbol": row.symbol, "bar": b, "repeat_bar": rb,
                     "A_engine": out["A"], "B_engine": out["B"], "C_engine": out["C"],
                     "A_saved": row.A_hold_pct, "B_saved": row.B_early_exit_pct,
                     "C_saved": row.C_flip_pct})
    return pd.DataFrame(rows)


def f2_history(data):
    """Chronological per-strategy execution over every eligible crossing."""
    records, summaries, candidates = [], [], []
    for symbol, d in data.items():
        z, o, sp = d["z"], d["open"], d["spread"]
        er_t, vol_t = tercile(causal_percentile(d["er"])), tercile(causal_percentile(d["vol"]))
        dates = d["dates"]
        n = len(z)
        cross_bar, cross_sign = [], []
        for i in range(1, n):
            if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
                if z[i - 1] > -2 >= z[i]:
                    cross_bar.append(i); cross_sign.append(-1)
                elif z[i - 1] < 2 <= z[i]:
                    cross_bar.append(i); cross_sign.append(1)
        for strat in "ABC":
            state = 0            # 0 flat, 1 reversal, 2 momentum
            entry = sched = repeat = None
            lock = -1
            consumed = set()
            trades = []
            holding = []
            for i in range(1, n):
                if state == 1 and repeat is not None and i == repeat + 1:
                    exit_ret = leg(o, sp, entry, i, -parent_sign)
                    if strat == "B":
                        trades.append(exit_ret); holding.append(i - entry)
                        state, lock = 0, i + 1
                    elif strat == "C":
                        mom_ret = leg(o, sp, i, sched, parent_sign)
                        trades.append((1 + exit_ret) * (1 + mom_ret) - 1)
                        holding.append(sched - entry)
                        state = 0
                    repeat = None
                if state != 0 and i == sched:
                    if state == 1:
                        trades.append(leg(o, sp, entry, i, -parent_sign))
                        holding.append(i - entry)
                    state = 0
                if i - 1 in cross_bar and i > lock and state == 0:
                    j = cross_bar.index(i - 1)
                    sg = cross_sign[j]
                    if er_t[i - 1] == 2 and vol_t[i - 1] == 2 and (i - 1) not in consumed:
                        parent_sign = sg
                        state, entry, sched = 1, i, i + HOLD
                        repeat = next((bb for bb, ss in zip(cross_bar, cross_sign)
                                       if bb > i - 1 and ss == sg and bb < sched - 1
                                       and er_t[bb] == 2 and vol_t[bb] == 2), None)
                        if repeat is not None:
                            consumed.add(repeat)
                        candidates.append({"symbol": symbol, "strategy": strat,
                                           "signal_bar": i - 1, "signal_date": dates.iloc[i - 1],
                                           "disposition": "entered"})
                    else:
                        candidates.append({"symbol": symbol, "strategy": strat,
                                           "signal_bar": i - 1, "signal_date": dates.iloc[i - 1],
                                           "disposition": "skipped_locked_or_regime"})
            if state == 1:
                trades.append(leg(o, sp, entry, min(sched, n - 1), -parent_sign))
                holding.append(min(sched, n - 1) - entry)
            t = np.array(trades) * 100
            summaries.append({"symbol": symbol, "strategy": strat, "parents": len(t),
                              "mean_pct": t.mean() if len(t) else np.nan,
                              "median_pct": np.median(t) if len(t) else np.nan,
                              "win_pct": (t > 0).mean() * 100 if len(t) else np.nan,
                              "worst_pct": t.min() if len(t) else np.nan,
                              "worst5_mean_pct": np.sort(t)[:max(1, len(t) // 20)].mean() if len(t) else np.nan,
                              "avg_hold": np.mean(holding) if holding else np.nan})
    return pd.DataFrame(summaries), pd.DataFrame(candidates)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = load_all()
    matched = pd.read_csv(MATCHED)
    events = pd.read_csv(EVENTS)
    sign = {(r.symbol, r.bar): np.sign(r.z) for r in events.itertuples()}

    f1 = f1_replay(data, matched, sign)
    assert list(zip(f1.symbol, f1.bar)) == list(zip(matched.symbol, matched.bar)), "event keys differ"
    errs = {}
    for k in "ABC":
        errs[k] = (f1[f"{k}_engine"] - f1[f"{k}_saved"]).abs()
    f1["max_error"] = pd.concat(errs, axis=1).max(axis=1)
    f1.to_csv(OUT / "matched_replay.csv", index=False)
    print(f"Framework 1: {len(f1)} opportunities x 3 = {3 * len(f1)} returns")
    for k in "ABC":
        print(f"  {k}: max error {errs[k].max():.3e} pp | mean saved {f1[f'{k}_saved'].mean():+.6f}"
              f" | mean engine {f1[f'{k}_engine'].mean():+.6f}")
    fails = f1[f1["max_error"] > TOL]
    print(f"  mismatches above {TOL}: {len(fails)}")
    no_rep = f1[f1["repeat_bar"].isna()]
    print(f"  no-repeat A=B=C: {np.allclose(no_rep[['A_saved','B_saved','C_saved']], no_rep[['A_engine','B_engine','C_engine']])}")

    summ, cand = f2_history(data)
    summ.to_csv(OUT / "framework2_by_instrument.csv", index=False)
    cand.to_csv(OUT / "candidate_dispositions.csv", index=False)
    agg = summ.groupby("strategy").agg(instruments=("symbol", "nunique"),
                                      parents=("parents", "sum"),
                                      mean_pct=("mean_pct", "mean"),
                                      median_pct=("median_pct", "mean"),
                                      win_pct=("win_pct", "mean"),
                                      worst_pct=("worst_pct", "min"),
                                      worst5_mean_pct=("worst5_mean_pct", "mean"),
                                      avg_hold=("avg_hold", "mean")).reset_index()
    agg.to_csv(OUT / "framework2_aggregate.csv", index=False)
    print("\nFramework 2 (chronological, full history):")
    print(agg.round(3).to_string(index=False))
    print("\ncandidate dispositions:")
    print(cand.groupby(["strategy", "disposition"]).size().to_string())

    config = {"hold": HOLD, "entry_z": 2.0, "policy": "V1",
              "reconciliation_tolerance_pp": TOL,
              "matched_events": len(f1), "reconciled_returns": 3 * len(f1)}
    (OUT / "config.json").write_text(str(config))
    print(f"\nsaved to {OUT}")


if __name__ == "__main__":
    main()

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
    """Chronological per-strategy execution: no future scans, C stays in momentum.

    Decisions at a completed close, execution at the next open, liquidation by
    instrument-bar count (b+21). B is eligible for a fresh signal right after its
    early exit (the repeat signal itself is consumed). C keeps its momentum state
    until the original scheduled exit.
    """
    parents, candidates = [], []
    for symbol, d in data.items():
        z, o, sp, dates = d["z"], d["open"], d["spread"], d["dates"]
        er_t, vol_t = tercile(causal_percentile(d["er"])), tercile(causal_percentile(d["vol"]))
        n = len(z)
        cross = {}
        for i in range(1, n):
            if np.isfinite(z[i - 1]) and np.isfinite(z[i]):
                if z[i - 1] > -2 >= z[i]:
                    cross[i] = -1
                elif z[i - 1] < 2 <= z[i]:
                    cross[i] = 1
        for strat in "ABC":
            state, entry, sched, rep, psign, flip = 0, None, None, None, 0, None
            consumed = set()
            pid = 0
            for i in range(1, n):
                if state and i == sched:  # scheduled liquidation executes first
                    if state == 1:
                        ret = leg(o, sp, entry, i, -psign)
                    else:
                        ret = ((1 + leg(o, sp, entry, flip, -psign))
                               * (1 + leg(o, sp, flip, i, psign)) - 1)
                    parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                    "signal_bar": entry - 1, "entry_bar": entry,
                                    "scheduled_exit": sched, "actual_exit": i,
                                    "repeat_bar": rep, "flip_bar": flip,
                                    "return_pct": ret * 100, "exit_reason": "scheduled",
                                    "legs": 2 if state == 2 else 1})
                    state = 0
                sig = cross.get(i - 1)
                if sig is not None:
                    if state == 0:
                        if (i - 1) not in consumed and er_t[i - 1] == 2 and vol_t[i - 1] == 2:
                            pid += 1
                            entry, sched, psign, rep, flip = i, i + HOLD, sig, None, None
                            state = 1
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "entered"})
                        else:
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "skipped"})
                    elif state == 1:
                        if sig == psign and er_t[i - 1] == 2 and vol_t[i - 1] == 2 and i - 1 < sched - 1:
                            rep = i - 1
                            consumed.add(i - 1)
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "repeat"})
                            if strat == "B":
                                parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                                "signal_bar": entry - 1, "entry_bar": entry,
                                                "scheduled_exit": sched, "actual_exit": i,
                                                "repeat_bar": rep, "flip_bar": None,
                                                "return_pct": leg(o, sp, entry, i, -psign) * 100,
                                                "exit_reason": "early_exit", "legs": 1})
                                state = 0
                            elif strat == "C":
                                flip, state = i, 2
                        else:
                            candidates.append({"symbol": symbol, "strategy": strat,
                                               "signal_bar": i - 1,
                                               "signal_date": dates.iloc[i - 1],
                                               "disposition": "blocked_reversal"})
                    else:
                        candidates.append({"symbol": symbol, "strategy": strat,
                                           "signal_bar": i - 1,
                                           "signal_date": dates.iloc[i - 1],
                                           "disposition": "blocked_momentum"})
            if state:  # terminal liquidation at the last available bar
                last = n - 1
                if state == 1:
                    ret = leg(o, sp, entry, last, -psign)
                else:
                    ret = ((1 + leg(o, sp, entry, flip, -psign))
                           * (1 + leg(o, sp, flip, last, psign)) - 1)
                parents.append({"symbol": symbol, "strategy": strat, "parent": pid,
                                "signal_bar": entry - 1, "entry_bar": entry,
                                "scheduled_exit": sched, "actual_exit": last,
                                "repeat_bar": rep, "flip_bar": flip,
                                "return_pct": ret * 100, "exit_reason": "terminal",
                                "legs": 2 if state == 2 else 1})
    parents = pd.DataFrame(parents)
    stats = []
    for strat, g in parents.groupby("strategy"):
        r = g["return_pct"].to_numpy()
        stats.append({"strategy": strat, "parents": len(r), "mean_pct": r.mean(),
                      "median_pct": np.median(r), "win_pct": (r > 0).mean() * 100,
                      "worst_pct": r.min(),
                      "worst5_mean_pct": np.sort(r)[:max(1, int(round(0.05 * len(r))))].mean(),
                      "avg_hold": (g["actual_exit"] - g["entry_bar"]).mean(),
                      "early_exits": int((g["exit_reason"] == "early_exit").sum()),
                      "flips": int(g["flip_bar"].notna().sum()),
                      "terminal": int((g["exit_reason"] == "terminal").sum())})
    key = lambda df: sorted(zip(df["symbol"], df["entry_bar"]))
    a, cc = parents[parents.strategy == "A"], parents[parents.strategy == "C"]
    assert key(a) == key(cc), "A and C must share parent keys"
    return pd.DataFrame(stats), pd.DataFrame(candidates), parents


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

    agg, cand, parents = f2_history(data)
    parents.to_csv(OUT / "framework2_parents.csv", index=False)
    cand.to_csv(OUT / "candidate_dispositions.csv", index=False)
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

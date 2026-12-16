"""Standalone A/B verifier: rebuild returns from the exported fill ledgers.

Reads only the committed CSVs (no MT5 data and no production accounting
imports). For every parent of both strategies it rejects duplicate parent
keys, missing/duplicate legs, wrong execution sides or quotes, invalid
chronology, overlapping positions in the same strategy and instrument, and
residual quantity after the exit. Returns are reconstructed from signed fill
cash flows and explicit fees:

    net_pnl    = -sum(signed_qty * execution_price * multiplier) - sum(fees)
    return_pct = 100 * net_pnl / parent_starting_capital

Every reconstructed return must reconcile to engine equity within 1e-8
percentage points. Pooled statistics use the existing tail convention
max(1, round(0.05 * parent_count)) and the A/B attribution is rebuilt from the
same verified rows.

Usage:
    python scripts/check_strategy_ab.py [--results results/strategy_execution_v2]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TOL = 1e-8  # percentage points


def _require(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _fills_of(fills, symbol, parent):
    return fills[(fills["symbol"] == symbol) & (fills["parent"] == parent)]


def verify_strategy(name, parents, fills, tol=TOL):
    """Validate one strategy ledger and return one verified row per parent."""
    _require(len(parents) > 0, f"{name}: empty parent ledger")
    _require(np.isfinite(parents["return_pct"]).all(), f"{name}: nonfinite engine return")
    _require(np.isfinite(parents["starting_capital"]).all()
             and (parents["starting_capital"] > 0).all(), f"{name}: bad starting capital")

    keys = list(zip(parents["symbol"], parents["signal_bar"].astype(int)))
    _require(len(keys) == len(set(keys)), f"{name}: duplicate parent keys")

    fill_keys = set(zip(fills["symbol"], fills["parent"]))
    parent_keys = set(zip(parents["symbol"], parents["parent"]))
    _require(fill_keys == parent_keys,
             f"{name}: orphan fills or parents without fills")

    verified = []
    for row in parents.itertuples():
        f = _fills_of(fills, row.symbol, row.parent)
        _require(len(f) == 2, f"{name}/{row.symbol}/{row.signal_bar}: expected 2 fills")
        _require(sorted(f["leg"]) == ["entry", "exit"],
                 f"{name}/{row.symbol}/{row.signal_bar}: missing or duplicate leg")
        _require(f.iloc[0]["leg"] == "entry" and f.iloc[1]["leg"] == "exit",
                 f"{name}/{row.symbol}/{row.signal_bar}: fills out of order")
        entry, exit_ = f.iloc[0], f.iloc[1]

        want_entry = "buy" if row.side == "long" else "sell"
        _require(row.side in ("long", "short"), f"{name}/{row.symbol}/{row.signal_bar}: side")
        _require(entry["side"] == want_entry, f"{name}/{row.symbol}/{row.signal_bar}: entry side")
        _require(exit_["side"] == ("sell" if want_entry == "buy" else "buy"),
                 f"{name}/{row.symbol}/{row.signal_bar}: exit side")

        for leg in (entry, exit_):
            _require(leg["ask"] >= leg["bid"] > 0,
                     f"{name}/{row.symbol}/{row.signal_bar}: invalid quotes")
            _require(leg["price"] == (leg["ask"] if leg["side"] == "buy" else leg["bid"]),
                     f"{name}/{row.symbol}/{row.signal_bar}: wrong quote side")
            _require(np.isfinite(leg["qty"]) and leg["qty"] != 0,
                     f"{name}/{row.symbol}/{row.signal_bar}: invalid quantity")
            _require(np.isfinite(leg["multiplier"]) and leg["multiplier"] > 0,
                     f"{name}/{row.symbol}/{row.signal_bar}: invalid multiplier")
            _require(np.isfinite(leg["fees"]) and leg["fees"] >= 0,
                     f"{name}/{row.symbol}/{row.signal_bar}: invalid fees")
            if "signal_bar" in f.columns:
                _require(leg["signal_bar"] == row.signal_bar,
                         f"{name}/{row.symbol}/{row.signal_bar}: fill parent key")

        # chronology and bar/date bookkeeping
        _require(entry["bar"] == row.entry_bar, f"{name}/{row.symbol}/{row.signal_bar}: entry bar")
        _require(exit_["bar"] == row.exit_bar, f"{name}/{row.symbol}/{row.signal_bar}: exit bar")
        _require(pd.Timestamp(entry["date"]) == pd.Timestamp(row.entry_date),
                 f"{name}/{row.symbol}/{row.signal_bar}: entry date")
        _require(pd.Timestamp(exit_["date"]) == pd.Timestamp(row.exit_date),
                 f"{name}/{row.symbol}/{row.signal_bar}: exit date")
        _require(row.signal_bar == row.entry_bar - 1,
                 f"{name}/{row.symbol}/{row.signal_bar}: signal/entry chronology")
        _require(row.exit_bar <= row.scheduled_exit_bar,
                 f"{name}/{row.symbol}/{row.signal_bar}: exit after scheduled")
        repeat_bar = getattr(row, "repeat_bar", np.nan)
        if row.exit_reason == "early_exit":
            _require(pd.notna(repeat_bar),
                     f"{name}/{row.symbol}/{row.signal_bar}: early exit without repeat")
            _require(row.exit_bar == repeat_bar + 1,
                     f"{name}/{row.symbol}/{row.signal_bar}: early exit != repeat + 1")
            _require(row.exit_bar < row.scheduled_exit_bar,
                     f"{name}/{row.symbol}/{row.signal_bar}: early exit not strictly before scheduled")
        elif row.exit_reason == "scheduled":
            _require(row.exit_bar == row.scheduled_exit_bar,
                     f"{name}/{row.symbol}/{row.signal_bar}: scheduled exit bar")
        elif row.exit_reason == "terminal":
            _require(row.exit_bar >= row.entry_bar,
                     f"{name}/{row.symbol}/{row.signal_bar}: terminal chronology")
        else:
            raise AssertionError(f"{name}/{row.symbol}/{row.signal_bar}: bad exit reason")
        if row.exit_reason != "terminal":
            _require(row.entry_bar < row.exit_bar,
                     f"{name}/{row.symbol}/{row.signal_bar}: entry not before exit")

        # position fully closed: opposing signed quantities sum to zero
        _require(entry["qty"] * exit_["qty"] < 0,
                 f"{name}/{row.symbol}/{row.signal_bar}: quantities do not oppose")
        _require(abs(float(f["qty"].sum())) <= 1e-12,
                 f"{name}/{row.symbol}/{row.signal_bar}: residual quantity after exit")

        # independent return from signed cash flows and explicit fees
        net_pnl = -float((f["qty"] * f["price"] * f["multiplier"]).sum()) - float(f["fees"].sum())
        ret = 100.0 * net_pnl / float(row.starting_capital)
        _require(np.isfinite(ret), f"{name}/{row.symbol}/{row.signal_bar}: nonfinite return")
        _require(abs(ret - row.return_pct) <= tol,
                 f"{name}/{row.symbol}/{row.signal_bar}: return {ret!r} != engine {row.return_pct!r}")
        engine_equity = float(exit_["equity_after"])
        _require(abs(engine_equity - (row.starting_capital + net_pnl)) <= 1e-10,
                 f"{name}/{row.symbol}/{row.signal_bar}: ledger equity mismatch")

        verified.append({"symbol": row.symbol, "parent": row.parent,
                         "signal_bar": int(row.signal_bar), "side": row.side,
                         "entry_bar": int(row.entry_bar), "exit_bar": int(row.exit_bar),
                         "scheduled_exit_bar": int(row.scheduled_exit_bar),
                         "repeat_bar": repeat_bar, "exit_reason": row.exit_reason,
                         "return_pct": ret, "engine_return_pct": row.return_pct})

    out = pd.DataFrame(verified)

    # no overlapping positions inside one strategy and instrument (a shared
    # open is allowed: the old exit and the next entry execute at the same bar)
    for symbol, g in out.groupby("symbol"):
        g = g.sort_values("entry_bar")
        for prev, nxt in zip(g.itertuples(), list(g.itertuples())[1:]):
            _require(nxt.entry_bar >= prev.exit_bar,
                     f"{name}/{symbol}: overlapping positions {prev.signal_bar} -> {nxt.signal_bar}")
    return out


def pooled(rows):
    r = rows["return_pct"].to_numpy()
    tail = max(1, int(round(0.05 * len(r))))
    return {"parents": len(r), "mean_pct": r.mean(), "median_pct": np.median(r),
            "win_pct": (r > 0).mean() * 100, "worst_pct": r.min(),
            "worst5_mean_pct": np.sort(r)[:tail].mean(), "tail_n": tail,
            "avg_hold": (rows["exit_bar"] - rows["entry_bar"]).mean(),
            "early_exits": int((rows["exit_reason"] == "early_exit").sum())}


def attribution(a, b):
    u = a[["symbol", "signal_bar", "return_pct"]].rename(
        columns={"return_pct": "a_return_pct"}).merge(
        b[["symbol", "signal_bar", "return_pct"]].rename(
            columns={"return_pct": "b_return_pct"}),
        on=["symbol", "signal_bar"], how="outer", indicator=True)
    u["group"] = np.select(
        [u["_merge"] == "both", u["_merge"] == "left_only", u["_merge"] == "right_only"],
        ["shared", "displaced", "gained"], default="?")
    u = u.drop(columns="_merge").sort_values(["group", "symbol", "signal_bar"])
    rows = []
    for group in ("shared", "gained", "displaced"):
        g = u[u["group"] == group]
        rows.append({"group": group, "count": len(g),
                     "a_sum_pct": g["a_return_pct"].sum(min_count=1),
                     "a_mean_pct": g["a_return_pct"].mean(),
                     "b_sum_pct": g["b_return_pct"].sum(min_count=1),
                     "b_mean_pct": g["b_return_pct"].mean(),
                     "b_minus_a_mean_pct": (g["b_return_pct"] - g["a_return_pct"]).mean()})
    return u, pd.DataFrame(rows)


def run(results, tol=TOL):
    a_parents = pd.read_csv(results / "a_parents.csv")
    a_fills = pd.read_csv(results / "a_fills.csv")
    b_parents = pd.read_csv(results / "b_parents.csv")
    b_fills = pd.read_csv(results / "b_fills.csv")

    a = verify_strategy("A", a_parents, a_fills, tol)
    b = verify_strategy("B", b_parents, b_fills, tol)

    stats = pd.DataFrame([dict(strategy=name, **pooled(rows))
                          for name, rows in (("A", a), ("B", b))])
    print("pooled (from verified fill-derived returns):")
    print(stats.to_string(index=False, float_format=lambda v: f"{v:+.6f}"))

    u, summary = attribution(a, b)
    print("\nattribution:")
    print(summary.to_string(index=False, float_format=lambda v: f"{v:+.4f}"))

    sm = summary.set_index("group")
    n_a, n_b = len(a), len(b)
    _require(n_b - n_a == sm.loc["gained", "count"] - sm.loc["displaced", "count"],
             "count identity")
    a_recon = (sm.loc["shared", "a_sum_pct"] + sm.loc["displaced", "a_sum_pct"]) / n_a
    b_recon = (sm.loc["shared", "b_sum_pct"] + sm.loc["gained", "b_sum_pct"]) / n_b
    _require(abs(a_recon - a["return_pct"].mean()) <= tol, "A mean reconstruction")
    _require(abs(b_recon - b["return_pct"].mean()) <= tol, "B mean reconstruction")
    print(f"\nidentities: N_B-N_A={n_b - n_a}"
          f" gained-displaced={int(sm.loc['gained', 'count'] - sm.loc['displaced', 'count'])}"
          f" A recon {a_recon:+.6f}% B recon {b_recon:+.6f}%"
          f" shared paired B-A {sm.loc['shared', 'b_minus_a_mean_pct']:+.6f}%"
          f" overall B-A {b['return_pct'].mean() - a['return_pct'].mean():+.6f}%")

    committed = results / "b_attribution_summary.csv"
    if committed.exists():
        saved = pd.read_csv(committed).set_index("group")
        for group in ("shared", "gained", "displaced"):
            for col in ("count", "a_mean_pct", "b_mean_pct"):
                got, want = sm.loc[group, col], saved.loc[group, col]
                if pd.notna(want):
                    _require(abs(got - want) <= tol, f"attribution {group}/{col}: {got} != {want}")
        print("committed attribution summary reproduced")

    max_err = float((b["return_pct"] - b["engine_return_pct"]).abs().max())
    print(f"\nA parents {len(a)}  B parents {len(b)}  B early exits {stats.loc[1, 'early_exits']}"
          f"  max |reconstructed - engine| B {max_err:.3e} pp")
    print("OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path, default=ROOT / "results" / "strategy_execution_v2")
    args = ap.parse_args()
    try:
        run(args.results)
    except AssertionError as exc:
        print(f"FAIL: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Standalone verification of the exported Strategy A ledgers.

Reads only the exported CSVs (a_parents.csv, a_fills.csv) and the committed
historical selection (matched_opportunities.csv). For every parent it checks:

  * exactly one entry fill and one exit fill, in that order;
  * the entry side is the reversal of the signal and the exit closes it;
  * signed quantities are opposing and sum to zero;
  * each fill executes at the correct side of the quote (buy at ask,
    sell at bid) on the recorded bar and date;
  * the return, recomputed independently from signed fill cash flows and
    explicit fees, agrees with the engine equity and with historical A;
  * at a shared open (one parent exits while the next enters), the exit is
    settled first and the next parent's entry cannot change the previous
    parent's ending equity.

Usage:
    python scripts/check_strategy_a.py [--results results/strategy_execution_v2]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HIST = ROOT / "results" / "entry_sequence_v1" / "matched_opportunities.csv"
TOL = 1e-8  # percentage points


def check(results):
    parents = pd.read_csv(results / "a_parents.csv")
    fills = pd.read_csv(results / "a_fills.csv")
    hist = pd.read_csv(HIST)

    assert np.isfinite(parents["return_pct"]).all(), "nonfinite engine return"
    assert len(parents) == parents[["symbol", "signal_bar"]].drop_duplicates().shape[0], \
        "duplicate parent keys"
    assert len(fills) == 2 * len(parents), f"{len(fills)} fills for {len(parents)} parents"

    hist_map = {(r.symbol, int(r.bar)): r.A_hold_pct for r in hist.itertuples()}
    key_set = set(zip(parents["symbol"], parents["signal_bar"].astype(int)))
    assert key_set == set(hist_map), "parent keys differ from the committed history"

    def fills_of(symbol, parent):
        return fills[(fills["symbol"] == symbol) & (fills["parent"] == parent)]

    max_indep_engine = max_indep_hist = max_equity = 0.0
    shared_open = 0
    for row in parents.itertuples():
        f = fills_of(row.symbol, row.parent)
        assert len(f) == 2, f"{row.symbol}/{row.signal_bar}: expected 2 fills, got {len(f)}"
        entry, exit_ = f.iloc[0], f.iloc[1]
        assert (entry["leg"], exit_["leg"]) == ("entry", "exit"), "fills out of order"

        expected_side = "long" if row.signal_z < 0 else "short"
        assert row.side == expected_side, f"{row.symbol}/{row.signal_bar}: side"
        want_entry = "buy" if row.side == "long" else "sell"
        assert entry["side"] == want_entry
        assert exit_["side"] == ("sell" if want_entry == "buy" else "buy")

        # one position opened and fully closed
        assert entry["qty"] * exit_["qty"] < 0, "quantities do not oppose"
        assert abs(entry["qty"] + exit_["qty"]) <= 1e-12 * max(abs(entry["qty"]), 1.0), \
            "signed quantities do not sum to zero"

        # execution bar, date and quote side
        assert entry["bar"] == row.entry_bar and exit_["bar"] == row.exit_bar
        assert row.signal_bar == row.entry_bar - 1
        assert row.scheduled_exit_bar == row.signal_bar + 21
        if row.exit_reason == "scheduled":
            assert row.exit_bar == row.scheduled_exit_bar
        assert pd.Timestamp(entry["date"]) == pd.Timestamp(row.entry_date)
        assert pd.Timestamp(exit_["date"]) == pd.Timestamp(row.exit_date)
        for x in (entry, exit_):
            assert x["price"] == (x["ask"] if x["side"] == "buy" else x["bid"]), \
                f"{row.symbol}/{row.signal_bar}: wrong quote side"
            assert x["ask"] >= x["bid"] > 0

        # independent equity from signed cash flows and explicit fees
        cash = float(-(f["qty"] * f["price"]).sum()) - float(f["fees"].sum())
        indep_pct = cash * 100.0
        assert np.isfinite(indep_pct)
        max_indep_engine = max(max_indep_engine, abs(indep_pct - row.return_pct))
        max_indep_hist = max(max_indep_hist, abs(indep_pct - hist_map[(row.symbol, row.signal_bar)]))
        engine_equity = 1.0 + row.return_pct / 100.0
        max_equity = max(max_equity, abs(exit_["equity_after"] - engine_equity))
        assert abs(indep_pct - row.return_pct) <= TOL
        assert abs(indep_pct - hist_map[(row.symbol, row.signal_bar)]) <= TOL

    # shared opens: the previous parent's exit row precedes the next entry row
    for symbol, g in parents.groupby("symbol"):
        g = g.sort_values("entry_bar")
        rows = list(g.itertuples())
        for prev, nxt in zip(rows, rows[1:]):
            if prev.exit_bar != nxt.entry_bar:
                continue
            shared_open += 1
            prev_exit = fills_of(symbol, prev.parent)
            prev_exit = prev_exit[prev_exit["leg"] == "exit"]
            next_entry = fills_of(symbol, nxt.parent)
            next_entry = next_entry[next_entry["leg"] == "entry"]
            assert len(prev_exit) == 1 and len(next_entry) == 1
            pe, ne = prev_exit.iloc[0], next_entry.iloc[0]
            assert prev_exit.index[0] < next_entry.index[0], \
                f"{symbol}/{prev.exit_bar}: next entry executed before the exit"
            assert pe["bar"] == ne["bar"] == prev.exit_bar == nxt.entry_bar
            assert (pe["bid"], pe["ask"]) == (ne["bid"], ne["ask"])
            # the previous parent's ending equity is fully determined by its own
            # fills and is settled before the next parent's entry at the same open
            prev_fills = fills_of(symbol, prev.parent)
            own_cash = (float(-(prev_fills["qty"] * prev_fills["price"]).sum())
                        - float(prev_fills["fees"].sum()))
            assert abs(own_cash * 100.0 - prev.return_pct) <= TOL
            assert abs(pe["equity_after"] - (1.0 + prev.return_pct / 100.0)) <= 1e-12

    print(f"parents checked:        {len(parents)}")
    print(f"fills checked:          {len(fills)}")
    print(f"shared-open handovers:  {shared_open}")
    print(f"max |indep - engine|:   {max_indep_engine:.3e} pp")
    print(f"max |indep - history|:  {max_indep_hist:.3e} pp")
    print(f"max |ledger - engine|:  {max_equity:.3e} (equity)")
    print("OK")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", type=Path,
                    default=ROOT / "results" / "strategy_execution_v2")
    args = ap.parse_args()
    check(args.results)


if __name__ == "__main__":
    main()

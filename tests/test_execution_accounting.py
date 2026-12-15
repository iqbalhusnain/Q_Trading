"""Independent reference reconciliation for the execution engine.

Runs deterministic randomized order sequences through the production engine
and replays the exported fills through an independent cash-flow implementation.
Also exports the machine-readable audit artifacts.

Run: python -m pytest tests/test_execution_accounting.py -q
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from reference_accounting import ReferenceAccount
from qtrading.execution.engine import ExecutionEngine, Order

OUT = HERE.parent / "results" / "execution_engine_v1"
TOL = 1e-9


def _sequence(seed, n_orders=60, capital=100_000.0):
    """One deterministic randomized valid order sequence; returns comparison rows."""
    rng = np.random.default_rng(seed)
    eng = ExecutionEngine(initial_capital=capital, max_leverage=1000.0)
    ref = ReferenceAccount(capital)
    price, spread = 100.0, 0.05
    rows = []
    for i in range(n_orders):
        price = max(1.0, price * (1 + rng.normal(0, 0.01)))
        spread = abs(rng.normal(0.05, 0.02)) + 0.001
        side = "buy" if rng.random() < 0.5 else "sell"
        qty = float(rng.integers(1, 5))
        eng.submit(Order(f"O{i}", "XX", side, qty, submitted_at=i - 1))
        fill = eng.execute(i, price, price + spread)[0]
        ref.apply(fill.signed_qty_delta, fill.price, fill.commission)
        st = eng.state()
        # documented reconciliation identity: production cash is the cash-flow
        # cash plus the open position's cost basis
        rows.append({
            "seed": seed, "step": i, "bid": price, "ask": price + spread,
            "qty_prod": eng.pos.quantity, "qty_ref": ref.qty,
            "avg_entry": eng.pos.avg_entry,
            "cash_prod": eng.cash, "cash_ref": ref.cash,
            "cash_identity_prod": ref.cash + ref.qty * ref.avg,
            "equity_prod": st.equity,
            "equity_ref": ref.equity(price, price + spread),
            "realized_prod": eng.realized, "realized_ref": ref.realized,
            "fees_prod": eng.fees, "fees_ref": ref.fees,
            "exposure_prod": st.gross_exposure,
        })
    return pd.DataFrame(rows)


def test_randomized_reference_reconciliation():
    frames = [_sequence(seed) for seed in range(1000)]
    allrows = pd.concat(frames, ignore_index=True)
    equity_err = (allrows["equity_prod"] - allrows["equity_ref"]).abs().max()
    cash_err = (allrows["cash_prod"] - allrows["cash_identity_prod"]).abs().max()
    realized_err = (allrows["realized_prod"] - allrows["realized_ref"]).abs().max()
    qty_err = (allrows["qty_prod"] - allrows["qty_ref"]).abs().max()
    fee_err = (allrows["fees_prod"] - allrows["fees_ref"]).abs().max()

    OUT.mkdir(parents=True, exist_ok=True)
    summary = pd.DataFrame([{
        "sequences": len(frames), "fills": len(allrows),
        "valuations": len(allrows),
        "max_equity_error": equity_err, "max_cash_identity_error": cash_err,
        "max_realized_error": realized_err, "max_qty_error": qty_err,
        "max_fee_error": fee_err,
        "failed_reconciliations": int(
            (np.abs(allrows["equity_prod"] - allrows["equity_ref"]) > TOL).sum()
            + (np.abs(allrows["cash_prod"] - allrows["cash_identity_prod"]) > TOL).sum()),
    }])
    summary.to_csv(OUT / "randomized_reconciliation_summary.csv", index=False)
    allrows.iloc[:2000].to_csv(OUT / "synthetic_equity_paths.csv", index=False)
    (OUT / "accounting_verification.json").write_text(json.dumps(
        {"tolerance": TOL, **summary.iloc[0].to_dict()}, indent=2))

    assert equity_err <= TOL
    assert cash_err <= TOL
    assert realized_err <= TOL
    assert qty_err <= TOL
    assert fee_err <= TOL


def test_synthetic_scenarios_exported():
    """Deterministic scenario paths (rising, falling, flat, gaps, spreads)."""
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, path, spread in [
            ("rising", np.linspace(100, 130, 30), np.linspace(0.2, 0.5, 30)),
            ("falling", np.linspace(130, 100, 30), np.linspace(0.3, 0.6, 30)),
            ("flat", np.full(30, 100.0), np.full(30, 0.4)),
            ("gap", np.r_[np.full(15, 100.0), np.full(15, 120.0)], np.full(30, 0.4))]:
        eng = ExecutionEngine(initial_capital=10_000.0, max_leverage=100.0)
        ref = ReferenceAccount(10_000.0)
        for i in range(1, 30):
            side = "buy" if (i // 5) % 2 == 0 else "sell"
            eng.submit(Order(f"{name}-{i}", "XX", side, 1, submitted_at=i - 1))
            fill = eng.execute(i, path[i], path[i] + spread[i])[0]
            ref.apply(fill.signed_qty_delta, fill.price)
            st = eng.state()
            rows.append({"scenario": name, "step": i, "price": path[i],
                         "spread": spread[i], "qty": eng.pos.quantity,
                         "equity_prod": st.equity,
                         "equity_ref": ref.equity(path[i], path[i] + spread[i])})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "synthetic_trade_examples.csv", index=False)
    assert (np.abs(out["equity_prod"] - out["equity_ref"]) < TOL).all()


def test_independent_reference_replay_commissions_slippage_reversal():
    """Hand-derived prices and fees from the submitted orders and quotes.

    Quotes: bar1 bid 100 spread 2 (ask 102); bar2 bid 110 spread 2 (ask 112);
    bar3 bid 105 spread 4 (ask 109). commission 0.5/unit, slippage 0.5 x spread.
      o1 buy  2 @ bar1: price 102 + 1 = 103, fee 1.0
      o2 sell 3 @ bar2: price 110 - 1 = 109, closes 2 long (+12), opens 1 short, fee 1.5
      o3 buy  2 @ bar3: rejected (submitted and executed at the same timestamp)
    """
    eng = ExecutionEngine(initial_capital=1000.0, commission_per_unit=0.5,
                          slippage_frac=0.5)
    ref = ReferenceAccount(1000.0)
    eng.submit(Order("o1", "XX", "buy", 2, submitted_at=0))
    fills = eng.execute(1, 100.0, 102.0)
    assert len(fills) == 1 and fills[0].price == 103.0 and fills[0].commission == 1.0
    ref.apply(fills[0].signed_qty_delta, fills[0].price, fills[0].commission)
    assert np.isclose(ref.equity(100.0, 102.0), 993.00)
    assert np.isclose(eng.state().equity, 993.00)

    eng.submit(Order("o2", "XX", "sell", 3, submitted_at=1))
    fills2 = eng.execute(2, 110.0, 112.0)
    assert len(fills2) == 1 and fills2[0].price == 109.0 and fills2[0].commission == 1.5
    ref.apply(fills2[0].signed_qty_delta, fills2[0].price, fills2[0].commission)
    assert np.isclose(ref.equity(110.0, 112.0), 1006.50)
    assert np.isclose(eng.state().equity, 1006.50)
    assert eng.pos.quantity == -1 and eng.pos.avg_entry == 109.0
    assert eng.realized == 12.0
    assert eng.cash == 1009.5
    assert eng.fees == 2.5

    eng.submit(Order("o3", "XX", "buy", 2, submitted_at=3))
    before = (len(eng.fills), eng.pos.quantity, eng.cash, eng.fees)
    with pytest.raises(ValueError):
        eng.execute(3, 105.0, 109.0)   # o3 cannot execute at its submission timestamp
    assert (len(eng.fills), eng.pos.quantity, eng.cash, eng.fees) == before
    assert eng.pending == {}
    assert [r["order_id"] for r in eng.rejections] == ["o3"]   # recorded exactly once
    retry = (len(eng.fills), eng.pos.quantity, eng.cash, eng.fees)
    assert eng.execute(4, 105.0, 109.0) == []                  # cannot fill later
    assert (len(eng.fills), eng.pos.quantity, eng.cash, eng.fees) == retry

    equity = eng.state().equity
    ref_equity = ref.equity(105.0, 109.0)
    assert np.isclose(equity, ref_equity)
    assert np.isclose(eng.cash, ref.cash + ref.qty * ref.avg)
    assert np.isclose(equity, 1009.5 + (-1) * (109.0 - 109.0))
    assert np.isclose(ref.equity(105.0, 109.0), 1009.50)

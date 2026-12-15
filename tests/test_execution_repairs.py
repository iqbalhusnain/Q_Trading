"""Regression tests for the four reproduced engine defects (Assignment 2A.1).

Each test exercises the production API and was first run against the defective
implementation (observed failures are recorded in the commit history and in
results/execution_engine_v1_1/before_after.csv).
"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qtrading.execution.engine import (AccountStatus, ChronologicalRunner,
                                       ExecutionEngine, Order)


# --- 1. atomic rejection ------------------------------------------------------

def test_rejection_is_atomic_and_retry_safe():
    e = ExecutionEngine(initial_capital=100.0, max_leverage=1.0)
    e.submit(Order("o1", "XX", "buy", 2, submitted_at=0))
    with pytest.raises(ValueError):
        e.execute(1, 100.0, 100.0)
    st = e.state()
    assert e.pos.quantity == 0
    assert st.cash == 100.0 and st.equity == 100.0
    assert len(e.fills) == 0 and e.fees == 0.0
    assert "o1" not in e.pending
    assert e.rejections[-1]["order_id"] == "o1"
    assert e.execute(2, 100.0, 100.0) == []          # retry cannot double the position
    with pytest.raises(ValueError):
        e.submit(Order("o1", "XX", "buy", 2, submitted_at=2))  # duplicate-ID protection
    assert e.pos.quantity == 0


def test_batch_policy_per_order_processing():
    """Earlier valid fills stand and are removed from pending; the invalid order is rejected."""
    e = ExecutionEngine(initial_capital=100.0, max_leverage=1.0)
    e.submit(Order("a_valid", "XX", "buy", 1, submitted_at=0))
    e.submit(Order("b_invalid", "XX", "buy", 2, submitted_at=0))
    with pytest.raises(ValueError):
        e.execute(1, 100.0, 100.0)
    assert e.pos.quantity == 1                      # the valid fill was applied once
    assert len(e.fills) == 1
    assert e.pending == {}
    assert e.execute(2, 100.0, 100.0) == []          # no duplicates on retry
    assert e.pos.quantity == 1


def test_closing_above_leverage_cap_allowed():
    e = ExecutionEngine(initial_capital=100.0, max_leverage=1.0)
    e.submit(Order("s1", "XX", "sell", 1, submitted_at=0))
    e.execute(1, 100.0, 100.0)
    e.mark(150.0, 150.0)                            # equity 50, notional 150 > cap
    e.submit(Order("cover", "XX", "buy", 1, submitted_at=2))
    e.execute(3, 150.0, 150.0)                       # reducing exposure must execute
    assert e.pos.quantity == 0


# --- 2. insolvency on every valuation -----------------------------------------

def test_insolvency_enforced_on_marks():
    e = ExecutionEngine(initial_capital=100.0, max_leverage=3.0)
    e.submit(Order("o1", "XX", "sell", 1, submitted_at=0))
    e.execute(1, 100.0, 100.0)
    eq = e.mark(250.0, 250.0, timestamp=2)
    assert eq == -50.0
    assert e.status == AccountStatus.FAILED
    assert e.failed_at == 2
    assert e.mark(100.0, 100.0, timestamp=3) == -50.0   # no recovery
    assert e.status == AccountStatus.FAILED
    with pytest.raises(RuntimeError):
        e.submit(Order("o2", "XX", "buy", 1, submitted_at=3))


def test_insolvency_exactly_zero():
    e = ExecutionEngine(initial_capital=100.0, max_leverage=3.0)
    e.submit(Order("o1", "XX", "sell", 1, submitted_at=0))
    e.execute(1, 100.0, 100.0)
    assert e.mark(200.0, 200.0, timestamp=2) == 0.0
    assert e.status == AccountStatus.FAILED
    assert e.terminal_equity == 0.0


def test_gap_failure_blocks_pending_orders():
    e = ExecutionEngine(initial_capital=100.0, max_leverage=3.0)
    e.submit(Order("o1", "XX", "sell", 1, submitted_at=0))
    e.execute(1, 100.0, 100.0)
    e.submit(Order("o2", "XX", "sell", 1, submitted_at=1))
    e.execute(2, 250.0, 250.0)   # gap exhausts equity: pending must not execute
    assert e.status == AccountStatus.FAILED
    assert e.pos.quantity == -1 and len(e.fills) == 1


# --- 3. close mark before the callback ----------------------------------------

_BARS = [{"timestamp": i, "open": 100.0, "high": 131.0, "low": 99.0, "close": close,
          "spread": spread}
         for i, (close, spread) in enumerate([(100.0, 0.0), (130.0, 0.0), (131.0, 0.0)])]


def test_close_mark_before_callback_long():
    e = ExecutionEngine(initial_capital=1000.0)
    seen = {}

    def on_bar(engine, ts, bar):
        if ts == 0:
            engine.submit(Order("o1", "XX", "buy", 1, submitted_at=ts))
        if ts == 1 and engine.pos.quantity == 1:
            st = engine.state()
            seen.update(qty=engine.pos.quantity, cash=st.cash,
                        unrealized=st.unrealized, equity=st.equity)

    ChronologicalRunner(e, on_bar).run(_BARS)
    assert seen == {"qty": 1, "cash": 1000.0, "unrealized": 30.0, "equity": 1030.0}


def test_close_mark_short_uses_ask():
    bars = [{"timestamp": i, "open": 100.0, "high": 101.0, "low": 89.0, "close": close,
             "spread": 2.0} for i, close in enumerate([100.0, 90.0, 90.0])]
    e = ExecutionEngine(initial_capital=1000.0)
    seen = {}

    def on_bar(engine, ts, bar):
        if ts == 0:
            engine.submit(Order("o1", "XX", "sell", 1, submitted_at=ts))
        if ts == 1 and engine.pos.quantity == -1:
            seen["unrealized"] = engine.state().unrealized

    ChronologicalRunner(e, on_bar).run(bars)
    assert seen["unrealized"] == (100.0 - 92.0)  # short marked at close + spread


def test_close_mark_insolvency_prevents_trading():
    bars = [{"timestamp": i, "open": 100.0, "high": 251.0, "low": 99.0, "close": close,
             "spread": 0.0} for i, close in enumerate([100.0, 250.0, 251.0])]
    e = ExecutionEngine(initial_capital=100.0, max_leverage=3.0)

    def on_bar(engine, ts, bar):
        if ts == 0:
            engine.submit(Order("o1", "XX", "sell", 1, submitted_at=ts))

    ChronologicalRunner(e, on_bar).run(bars)
    assert e.status == AccountStatus.FAILED       # the close mark exhausted equity
    with pytest.raises(RuntimeError):              # no further trading, by any path
        e.submit(Order("o2", "XX", "buy", 1, submitted_at=9))


# --- 4. deterministic, idempotent end-of-data liquidation ----------------------

def test_final_bar_cleanup():
    bars = [{"timestamp": i, "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i,
             "close": 100.5 + i, "spread": 0.5} for i in range(3)]
    e = ExecutionEngine(initial_capital=1000.0)

    def on_bar(engine, ts, bar):
        if ts == 0:
            engine.submit(Order("o1", "XX", "buy", 1, submitted_at=ts))
        if ts == 2:
            engine.submit(Order("late", "XX", "buy", 1, submitted_at=ts))

    ChronologicalRunner(e, on_bar).run(bars)
    assert e.pos.quantity == 0
    assert e.pending == {}
    assert [o["order_id"] for o in e.expired] == ["late"]
    assert "late" not in [f.order_id for f in e.fills]
    liq = [f for f in e.fills if f.reason == "end_of_data"]
    assert len(liq) == 1
    before = (len(e.fills), e.state().equity, e.fees, e.pos.quantity)
    e.liquidate(bars[-1]["timestamp"], bars[-1]["close"],
                bars[-1]["close"] + bars[-1]["spread"])
    assert (len(e.fills), e.state().equity, e.fees, e.pos.quantity) == before


def test_final_bar_flat_account():
    bars = [{"timestamp": i, "open": 100.0, "high": 100.0, "low": 100.0,
             "close": 100.0, "spread": 0.5} for i in range(3)]
    e = ExecutionEngine(initial_capital=1000.0)

    def on_bar(engine, ts, bar):
        if ts == 2:
            engine.submit(Order("late", "XX", "buy", 1, submitted_at=ts))

    ChronologicalRunner(e, on_bar).run(bars)
    assert e.pos.quantity == 0 and e.pending == {}
    assert len([f for f in e.fills if f.reason == "end_of_data"]) == 0

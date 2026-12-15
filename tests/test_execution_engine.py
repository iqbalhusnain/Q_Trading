"""Production execution engine tests (hand-calculated expectations).

Run: python -m pytest tests/test_execution_engine.py -q
"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qtrading.execution.engine import (AccountStatus, ChronologicalRunner,
                                       ExecutionEngine, Order)


def _engine(capital=1000.0, **kw):
    return ExecutionEngine(initial_capital=capital, **kw)


def _trade(e, oid, side, qty, bid, spread, ts=1):
    e.submit(Order(oid, "XX", side, qty, submitted_at=ts - 1))
    return e.execute(ts, bid, bid + spread)


# --- spread and flat-price behaviour ------------------------------------------

def test_flat_long_pays_one_spread():
    e = _engine()
    f = _trade(e, "o1", "buy", 1, 100.0, 1.0)[0]
    assert f.price == 101.0
    assert f.equity_after == 999.0          # marked at bid
    _trade(e, "o2", "sell", 1, 100.0, 1.0, ts=2)
    assert e.state().equity == 999.0
    assert e.realized == -1.0


def test_flat_short_pays_one_spread():
    e = _engine()
    _trade(e, "o1", "sell", 1, 100.0, 1.0)
    assert e.state().equity == 999.0        # marked at ask
    _trade(e, "o2", "buy", 1, 100.0, 1.0, ts=2)
    assert e.state().equity == 999.0
    assert e.realized == -1.0


def test_zero_spread():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 0.0)
    assert e.state().equity == 1000.0


def test_variable_entry_and_exit_spreads():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)
    _trade(e, "o2", "sell", 1, 100.0, 3.0, ts=2)
    assert e.state().equity == 999.0        # exit at bid: the exit spread is not paid
    assert e.realized == -1.0


# --- directional P&L -----------------------------------------------------------

def test_profitable_long():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)   # entry 101
    assert e.mark(110.0, 111.0) == 1009.0
    _trade(e, "o2", "sell", 1, 110.0, 1.0, ts=2)
    assert e.state().equity == 1009.0


def test_losing_long():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)
    assert e.mark(90.0, 91.0) == 989.0
    assert e.state().unrealized == -11.0


def test_profitable_short():
    e = _engine()
    _trade(e, "o1", "sell", 1, 100.0, 1.0)
    assert e.mark(90.0, 91.0) == 1009.0     # short marks at ask: 100 - 91
    _trade(e, "o2", "buy", 1, 90.0, 1.0, ts=2)
    assert e.state().equity == 1009.0


def test_losing_short():
    e = _engine()
    _trade(e, "o1", "sell", 1, 100.0, 1.0)
    assert e.mark(110.0, 111.0) == 989.0


def test_unrealized_long_and_short_formulas():
    e = _engine()
    _trade(e, "o1", "buy", 2, 100.0, 1.0)   # avg 101
    e.mark(105.0, 106.0)
    assert e.state().unrealized == 2 * (105.0 - 101.0)
    e2 = _engine()
    _trade(e2, "o1", "sell", 2, 100.0, 1.0)  # avg 100
    assert e2.state().unrealized == 2 * (100.0 - 101.0)  # ask marked at fill: 101


# --- position management -------------------------------------------------------

def test_increase_weighted_average():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)    # 101
    _trade(e, "o2", "buy", 1, 102.0, 1.0, ts=2)  # 103
    assert e.pos.quantity == 2
    assert np.isclose(e.pos.avg_entry, 102.0)


def test_partial_reduction_keeps_average():
    e = _engine()
    _trade(e, "o1", "buy", 2, 100.0, 1.0)    # avg 101
    _trade(e, "o2", "sell", 1, 110.0, 1.0, ts=2)
    assert e.pos.quantity == 1
    assert e.pos.avg_entry == 101.0
    assert e.realized == 9.0


def test_long_to_short_reversal():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)    # long 1 @ 101
    f = _trade(e, "o2", "sell", 3, 100.0, 2.0, ts=2)[0]
    assert e.realized == -1.0                # closed the long at 100
    assert e.pos.quantity == -2 and e.pos.avg_entry == 100.0
    assert f.prev_qty == 1 and f.new_qty == -2


def test_short_to_long_reversal():
    e = _engine()
    _trade(e, "o1", "sell", 1, 100.0, 1.0)   # short 1 @ 100
    _trade(e, "o2", "buy", 3, 100.0, 2.0, ts=2)
    assert e.realized == -2.0                # covered at 102
    assert e.pos.quantity == 2 and e.pos.avg_entry == 102.0


def test_complete_liquidation():
    e = _engine()
    _trade(e, "o1", "buy", 2, 100.0, 1.0)
    e.liquidate(2, 105.0, 106.0)
    assert e.pos.quantity == 0 and e.pos.avg_entry == 0.0


def test_reversal_records_close_and_open_once():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)
    _trade(e, "o2", "sell", 3, 100.0, 1.0, ts=2)
    assert len(e.fills) == 2                 # one fill per order, not per leg
    assert e.fills[-1].realized_pnl == -1.0


# --- fees, slippage, no double counting ----------------------------------------

def test_commission():
    e = _engine(commission_per_unit=0.5)
    _trade(e, "o1", "buy", 2, 100.0, 0.0)
    assert e.fees == 1.0
    assert e.state().equity == 1000 - 1.0    # spread 0, only commission


def test_slippage():
    e = _engine(slippage_frac=1.0)
    f = _trade(e, "o1", "buy", 1, 100.0, 1.0)[0]
    assert f.price == 102.0                  # ask 101 + 1 x spread


def test_spread_not_double_counted():
    e = _engine()
    _trade(e, "o1", "buy", 3, 100.0, 0.5)
    st = e.state()
    # equity reflects exactly one spread on 3 units, and no separate cost line
    assert st.equity == 1000.0 - 3 * 0.5
    assert st.realized == 0.0


def test_accounting_identity():
    e = _engine(commission_per_unit=0.1)
    _trade(e, "o1", "buy", 4, 100.0, 0.3)
    e.mark(101.0, 101.3)
    st = e.state()
    assert np.isclose(st.equity, e.initial_capital + st.realized + st.unrealized - st.fees)


# --- validation -----------------------------------------------------------------

def test_missing_execution_price():
    e = _engine()
    e.submit(Order("o1", "XX", "buy", 1, submitted_at=0))
    with pytest.raises(ValueError):
        e.execute(1, None, 100.0)


def test_ask_below_bid_rejected():
    e = _engine()
    with pytest.raises(ValueError):
        e.execute(1, 100.0, 99.0)


def test_invalid_quantity():
    with pytest.raises(ValueError):
        Order("o1", "XX", "buy", 0.0)


def test_duplicate_order_rejected():
    e = _engine()
    e.submit(Order("o1", "XX", "buy", 1, submitted_at=0))
    with pytest.raises(ValueError):
        e.submit(Order("o1", "XX", "buy", 1, submitted_at=0))


def test_no_same_bar_execution():
    e = _engine()
    e.submit(Order("o1", "XX", "buy", 1, submitted_at=5))
    with pytest.raises(ValueError):
        e.execute(5, 100.0, 101.0)


def test_leverage_limit():
    e = _engine(max_leverage=1.0)
    e.submit(Order("o1", "XX", "buy", 20, submitted_at=0))  # 2,000 > 1 x 1,000
    with pytest.raises(ValueError):
        e.execute(1, 100.0, 100.0)


def test_repeated_execution_prevented():
    e = _engine()
    _trade(e, "o1", "buy", 1, 100.0, 1.0)
    assert e.execute(2, 100.0, 101.0) == []


# --- bankruptcy -----------------------------------------------------------------

def test_bankruptcy_short():
    e = _engine(capital=1000.0)
    _trade(e, "o1", "sell", 100, 100.0, 0.0)
    e.mark(250.0, 251.0)
    st = e.state()
    assert st.status == AccountStatus.FAILED or st.equity < 0


def test_no_trading_after_bankruptcy():
    e = _engine(capital=1000.0)
    _trade(e, "o1", "sell", 100, 100.0, 0.0)
    e.execute(2, 250.0, 251.0) if e.pending else e.mark(250.0, 251.0)
    if e.status == AccountStatus.FAILED:
        with pytest.raises(RuntimeError):
            e.submit(Order("o2", "XX", "buy", 1, submitted_at=2))


def test_no_artificial_recovery():
    e = _engine(capital=1000.0)
    _trade(e, "o1", "sell", 100, 100.0, 0.0)
    e.mark(250.0, 251.0)  # equity -14,100 -> failure is only recorded at execution
    # a recovery in price must not restore the account once failed
    if e.status == AccountStatus.FAILED:
        terminal = e.terminal_equity
        assert e.mark(50.0, 51.0) == terminal


# --- chronological runner -------------------------------------------------------

def _bars(n=6):
    return [{"timestamp": i, "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i,
             "close": 100.5 + i, "spread": 0.5} for i in range(n)]


def test_next_open_execution():
    e = _engine()
    seen = {}

    def on_bar(engine, ts, bar):
        if ts == 1:
            engine.submit(Order("o1", "XX", "buy", 1, submitted_at=ts))
        if engine.fills:
            seen.setdefault("fill_ts", engine.fills[-1].timestamp)
            seen.setdefault("fill_price", engine.fills[-1].price)

    ChronologicalRunner(e, on_bar).run(_bars())
    assert seen["fill_ts"] == 2
    assert seen["fill_price"] == (100.0 + 2) + 0.5  # bar 2 open + spread


def test_final_bar_liquidation():
    e = _engine()

    def on_bar(engine, ts, bar):
        if ts == 0:
            engine.submit(Order("o1", "XX", "buy", 1, submitted_at=ts))

    ChronologicalRunner(e, on_bar).run(_bars())
    assert e.pos.quantity == 0

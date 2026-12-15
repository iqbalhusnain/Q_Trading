"""Legacy fixed-unit spread-cost regression (backtest.py).

Fixture: constant price 100, initial equity 1,000, quantity 1, entry spread 1,
exit spread 3.
  long:  buy 101, sell 100  -> equity 999, spread cost 1 (was reported as 4)
  short: sell 100, cover 103 -> equity 997, spread cost 3 (was reported as 4)
"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from backtest import run_backtest


def _run(target, spreads, units=1.0, equity=1000.0):
    n = len(spreads)
    df = pd.DataFrame({"datetime": pd.date_range("2020-01-01", periods=n, freq="D"),
                       "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0,
                       "spread": spreads})
    return run_backtest(df, pd.Series(target, dtype=float), units=units,
                        point=1.0, initial_equity=equity, bars_per_year=252)


def test_legacy_long_spread_costs():
    spreads = [0, 1, 0, 0, 0, 0, 3, 0]
    target = [1, 1, 1, 1, 1, 0, 0, 0]  # buy at open 1, sell at open 6
    eq, stats = _run(target, spreads)
    assert eq.iloc[-1] == 999
    assert stats["costs"] == 1  # the defect reported 1 + 3 = 4
    assert stats["net_pnl"] == -1


def test_legacy_short_spread_costs():
    spreads = [0, 1, 0, 0, 0, 0, 3, 0]
    target = [-1, -1, -1, -1, -1, 0, 0, 0]  # sell at open 1, cover at open 6
    eq, stats = _run(target, spreads)
    assert eq.iloc[-1] == 997
    assert stats["costs"] == 3  # the defect reported 4
    assert stats["net_pnl"] == -3


def test_legacy_spread_cost_equals_equity_loss_for_long():
    spreads = [0, 2, 0, 0, 0, 0, 5, 0]
    target = [1, 1, 1, 1, 1, 0, 0, 0]
    eq, stats = _run(target, spreads)
    assert stats["costs"] == 1000 - eq.iloc[-1]  # only the buy pays the spread


def test_legacy_unaffected_equity_results():
    """The fix changes reporting only: equity paths are identical."""
    spreads = [0, 1, 0, 0, 0, 0, 3, 0]
    target = [1, 1, 1, 1, 1, 0, 0, 0]
    eq, stats = _run(target, spreads)
    assert eq.iloc[1] == 999  # bought at 101, marked at 100

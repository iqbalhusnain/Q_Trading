"""Regressions for Strategy A signal indexing and shared-open execution.

Signal convention under test: a crossing detected by comparing z[b-1] with
z[b] is stored under key b, regime eligibility is read at that same close b,
and at open i the signal consumed is the one from close i-1.  The resulting
parent is signal_bar=b, entry_bar=b+1, scheduled_exit_bar=b+21.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from strategy_execution import run_a_series


def _series(n, z, spreads=None, er_t=None, vol_t=None, opens=None):
    o = np.asarray(opens if opens is not None else 100.0 + np.arange(n), dtype=float)
    sp = np.asarray(spreads if spreads is not None else np.full(n, 0.4), dtype=float)
    er_t = np.asarray(er_t if er_t is not None else np.full(n, 2), dtype=int)
    vol_t = np.asarray(vol_t if vol_t is not None else np.full(n, 2), dtype=int)
    dates = pd.Series(pd.date_range("2000-01-01", periods=n, freq="D"))
    return o, o.copy(), sp, dates, np.asarray(z, dtype=float), er_t, vol_t


def _boundary_z(n=90):
    """Crossings at closes 30 (low), 49 (high) and 50 (low)."""
    z = np.full(n, -1.5)
    z[30:49] = -2.5      # close 30 crosses below -2
    z[49] = 2.5         # close 49 crosses above +2
    z[50:] = -2.5       # close 50 crosses back below -2
    return z


def test_boundary_shared_open_and_blocked_signal():
    n = 90
    o, c, sp, dates, z, er_t, vol_t = _series(n, _boundary_z(n))
    fills, parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")

    # 30 accepted (entry 31, exit 51); 49 blocked while occupied; 50 accepted
    # at the shared open 51 only after the first parent has been liquidated.
    assert list(parents["signal_bar"]) == [30, 50]
    first, second = parents.itertuples()
    assert (first.entry_bar, first.scheduled_exit_bar, first.exit_bar) == (31, 51, 51)
    assert first.exit_reason == "scheduled"
    assert (second.entry_bar, second.scheduled_exit_bar, second.exit_bar) == (51, 71, 71)

    # Distinct adjacent opens: an entry one bar early would fill at 130, not 131.
    got = [(f.parent, f.leg, f.bar, f.side, f.price) for f in fills.itertuples()]
    assert got == [
        (1, "entry", 31, "buy", 131.4),
        (1, "exit", 51, "sell", 151.0),
        (2, "entry", 51, "buy", 151.4),
        (2, "exit", 71, "sell", 171.0),
    ]
    # The first parent's ending equity is settled by its own exit fill before
    # the next parent's entry at the same open, and the second parent's return
    # is computed from its own fills alone.
    assert fills.iloc[1].equity_after == pytest.approx(1.0 + first.return_pct / 100)
    entry2, exit2 = fills.iloc[2], fills.iloc[3]
    independent2 = (-entry2.qty * entry2.price - exit2.qty * exit2.price
                    - entry2.fees - exit2.fees) * 100
    assert second.return_pct == pytest.approx(independent2)


def test_entry_uses_ask_and_unequal_exit_spread_is_irrelevant_to_bid_exit():
    n = 40
    spreads = np.full(n, 0.1)
    spreads[11] = 0.8   # entry ask = open + 0.8
    spreads[31] = 0.2   # exit is a sell at bid = open, spread not paid
    z = np.full(n, -1.0)
    z[10:] = -2.5       # one low crossing at close 10
    o, c, sp, dates, z, er_t, vol_t = _series(n, z, spreads=spreads)
    fills, parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")

    assert len(parents) == 1
    row = parents.iloc[0]
    assert (row.signal_bar, row.entry_bar, row.scheduled_exit_bar, row.exit_bar) == (10, 11, 31, 31)
    assert [(f.leg, f.bar, f.side, f.price) for f in fills.itertuples()] == [
        ("entry", 11, "buy", 111.8),
        ("exit", 31, "sell", 131.0),
    ]
    assert fills.iloc[0].qty == pytest.approx(1.0 / 111.8)
    assert fills.iloc[0].qty + fills.iloc[1].qty == pytest.approx(0.0)
    assert row.return_pct == pytest.approx((131.0 / 111.8 - 1.0) * 100)


def test_regime_is_read_at_the_crossing_close():
    n = 60
    z = np.full(n, -1.0)
    z[20:] = -2.5       # low crossing at close 20

    er_t = np.full(n, 2)
    er_t[19] = 0       # previous close not strong: must not matter
    o, c, sp, dates, _, _, vol_t = _series(n, z, er_t=er_t)
    _, parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    assert list(parents["signal_bar"]) == [20]

    er_t = np.full(n, 2)
    er_t[20] = 0       # crossing close not strong: must block
    _, parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    assert parents.empty

    vol_t = np.full(n, 2)
    vol_t[20] = 0      # same for the volatility tercile
    er_t = np.full(n, 2)
    _, parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    assert parents.empty

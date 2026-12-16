"""Production-path timing regressions for Strategy B (early exit + re-entry)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from strategy_execution import run_a_series, run_b_series


def _series(n, z, spreads=None, er_t=None, vol_t=None):
    o = 100.0 + np.arange(n, dtype=float)   # distinct adjacent opens
    sp = np.asarray(spreads if spreads is not None else np.full(n, 0.4), dtype=float)
    er_t = np.asarray(er_t if er_t is not None else np.full(n, 2), dtype=int)
    vol_t = np.asarray(vol_t if vol_t is not None else np.full(n, 2), dtype=int)
    dates = pd.Series(pd.date_range("2000-01-01", periods=n, freq="D"))
    return o, o.copy(), sp, dates, np.asarray(z, dtype=float), er_t, vol_t


def _run(n, z, **kw):
    return run_b_series(*_series(n, z, **kw), symbol="XX")


def _fills(fills):
    return [(f.parent, f.leg, f.bar, f.side, f.price) for f in fills.itertuples()]


@pytest.mark.parametrize("after,sp_entry,sp_exit,entry_side,entry_px,exit_side,exit_px", [
    (-2.5, 0.8, 0.2, "buy", 111.8, "sell", 131.0),    # long reversal
    (2.5, 0.3, 0.8, "sell", 111.0, "buy", 131.8),     # short reversal
])
def test_round_trip_unequal_spreads(after, sp_entry, sp_exit, entry_side, entry_px,
                                   exit_side, exit_px):
    n = 40
    spreads = np.full(n, 0.4)
    spreads[11], spreads[31] = sp_entry, sp_exit
    z = np.full(n, -1.0 if after < 0 else 1.0)
    z[10:] = after
    fills, parents, _, _ = _run(n, z, spreads=spreads)

    assert len(parents) == 1
    row = parents.iloc[0]
    assert (row.signal_bar, row.entry_bar, row.scheduled_exit_bar, row.exit_bar) == (10, 11, 31, 31)
    assert row.exit_reason == "scheduled" and pd.isna(row.repeat_bar)
    assert _fills(fills) == [
        (1, "entry", 11, entry_side, entry_px),
        (1, "exit", 31, exit_side, exit_px),
    ]
    assert row.return_pct == pytest.approx(
        (exit_px / entry_px - 1.0) * 100 if entry_side == "buy"
        else (entry_px - exit_px) / entry_px * 100)


def test_repeat_early_exit_and_immediate_reentry_no_cooldown():
    n = 60
    z = np.full(n, 2.5)
    z[:10] = -1.0
    z[10:20] = -2.5
    z[19] = -1.5
    z[20] = -2.5          # same-direction repeat at close 20
    z[21] = 2.5          # fresh opposite extreme at close 21
    spreads = np.full(n, 0.4)
    spreads[11], spreads[21], spreads[22], spreads[42] = 0.5, 0.2, 0.7, 0.4
    fills, parents, signals, _ = _run(n, z, spreads=spreads)

    assert list(parents["parent"]) == [1, 2]
    first, second = parents.itertuples()
    assert (first.signal_bar, first.repeat_bar, first.exit_bar) == (10, 20, 21)
    assert first.repeat_signal_id == "XX:20"
    assert first.exit_reason == "early_exit"
    assert (second.signal_bar, second.entry_bar, second.scheduled_exit_bar) == (21, 22, 42)
    assert pd.isna(second.repeat_bar)

    assert _fills(fills) == [
        (1, "entry", 11, "buy", 111.5),
        (1, "exit", 21, "sell", 121.0),
        (2, "entry", 22, "sell", 122.0),   # would be 23 or missing under a cooldown
        (2, "exit", 42, "buy", 142.4),
    ]
    sig = signals.set_index("signal_bar")
    assert sig.loc[20, "disposition"] == "repeat" and sig.loc[20, "parent"] == 1
    assert sig.loc[21, "disposition"] == "entered" and sig.loc[21, "parent"] == 2


def test_opposite_direction_crossing_while_occupied_is_ignored():
    n = 40
    z = np.full(n, 2.5)
    z[:10] = -1.0
    z[10] = -2.5
    z[11:15] = 1.5
    z[15] = 2.5          # opposite-direction crossing while long
    fills, parents, signals, _ = _run(n, z)

    assert len(parents) == 1
    assert parents.iloc[0].exit_reason == "scheduled"
    assert parents.iloc[0].exit_bar == 31
    assert len(fills) == 2
    assert signals.set_index("signal_bar").loc[15, "disposition"] == "blocked_opposite"


def test_out_of_regime_repeat_does_not_exit():
    n = 40
    z = np.full(n, -2.5)
    z[:10] = -1.0
    z[10:20] = -2.5
    z[19] = -1.5
    z[20] = -2.5
    er_t = np.full(n, 2)
    er_t[20] = 0
    _, parents, signals, _ = _run(n, z, er_t=er_t)

    assert len(parents) == 1
    assert parents.iloc[0].exit_reason == "scheduled"
    assert parents.iloc[0].exit_bar == 31
    assert signals.set_index("signal_bar").loc[20, "disposition"] == "blocked_regime"


def test_no_actionable_repeat_reproduces_a():
    n = 40
    spreads = np.full(n, 0.3)
    spreads[11], spreads[31] = 0.9, 0.1
    z = np.full(n, -2.5)
    z[:10] = -1.0
    o, c, sp, dates, z, er_t, vol_t = _series(n, z, spreads=spreads)
    a_fills, a_parents = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    b_fills, b_parents, _, _ = run_b_series(o, c, sp, dates, z, er_t, vol_t, "XX")

    assert _fills(b_fills) == _fills(a_fills)
    assert b_parents.iloc[0].return_pct == pytest.approx(a_parents.iloc[0].return_pct)


def test_b_plus_20_is_not_an_early_exit_and_closes_before_reopening():
    n = 60
    z = np.full(n, -2.5)
    z[:10] = -1.0
    z[10] = -2.5
    z[11:30] = -1.5
    z[30] = -2.5         # same-direction crossing exactly at b+20 (b=10)
    fills, parents, signals, _ = _run(n, z)

    first, second = parents.itertuples()
    assert (first.signal_bar, first.exit_bar, first.exit_reason) == (10, 31, "scheduled")
    assert pd.isna(first.repeat_bar)
    assert (second.signal_bar, second.entry_bar, second.scheduled_exit_bar) == (30, 31, 51)
    assert _fills(fills) == [
        (1, "entry", 11, "buy", 111.4),
        (1, "exit", 31, "sell", 131.0),      # close first
        (2, "entry", 31, "buy", 131.4),      # then open the fresh parent
        (2, "exit", 51, "sell", 151.0),
    ]
    assert signals.set_index("signal_bar").loc[30, "disposition"] == "entered"


def test_terminal_liquidation_is_recorded_separately():
    n = 20
    z = np.full(n, -2.5)
    z[:10] = -1.0
    _, parents, _, terminal = _run(n, z)
    assert len(parents) == 1 and len(terminal) == 1
    assert parents.iloc[0].exit_reason == "terminal"
    assert parents.iloc[0].exit_bar == n - 1
    assert terminal.iloc[0].signal_bar == parents.iloc[0].signal_bar


def test_future_data_mutation_does_not_change_earlier_decisions():
    n = 100
    z = np.full(n, 2.5)
    z[:10] = -1.0
    z[10:20] = -2.5
    z[19] = -1.5
    z[20] = -2.5
    z[21] = 2.5
    spreads = np.full(n, 0.4)
    o, c, sp, dates, z, er_t, vol_t = _series(n, z, spreads=spreads)
    base_fills, base_parents, base_signals, _ = run_b_series(o, c, sp, dates, z, er_t, vol_t, "XX")

    cutoff = 36
    z2, o2, sp2 = z.copy(), o.copy(), sp.copy()
    z2[cutoff:] = np.where(np.arange(cutoff, n) % 2, 3.0, -3.0)
    o2[cutoff:] += 50.0
    sp2[cutoff:] = 2.0
    mut_fills, mut_parents, mut_signals, _ = run_b_series(o2, c, sp2, dates, z2, er_t, vol_t, "XX")

    for base, mut in ((base_fills, mut_fills), (base_signals, mut_signals)):
        before = base[base["bar" if "bar" in base else "signal_bar"] < cutoff].reset_index(drop=True)
        after = mut[mut["bar" if "bar" in mut else "signal_bar"] < cutoff].reset_index(drop=True)
        pd.testing.assert_frame_equal(before, after)
    before = base_parents[base_parents.exit_bar < cutoff].reset_index(drop=True)
    after = mut_parents[mut_parents.exit_bar < cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(before, after)

"""Production-path timing/sizing regressions for Strategy C (flip-to-momentum)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from strategy_execution import run_a_series, run_c_series


def _series(n, z, spreads=None, er_t=None, vol_t=None, opens=None):
    o = np.asarray(opens if opens is not None else 100.0 + np.arange(n), dtype=float)
    sp = np.asarray(spreads if spreads is not None else np.full(n, 0.4), dtype=float)
    er_t = np.asarray(er_t if er_t is not None else np.full(n, 2), dtype=int)
    vol_t = np.asarray(vol_t if vol_t is not None else np.full(n, 2), dtype=int)
    dates = pd.Series(pd.date_range("2000-01-01", periods=n, freq="D"))
    return o, o.copy(), sp, dates, np.asarray(z, dtype=float), er_t, vol_t


def _run(n, z, **kw):
    return run_c_series(*_series(n, z, **kw), symbol="XX")


def _fills(fills):
    return [(f.parent, f.leg, f.bar, f.side, round(float(f.qty), 10), round(float(f.price), 10), f.order_id)
            for f in fills.itertuples()]


def test_short_to_long_flip_hand_calculated():
    # Short at bid 100. At flip open bid/ask 108/110. Cover 0.01@110 => equity 0.90.
    # Buy 0.90/110@110. Exit at bid 121. Final equity 0.99, return -1%.
    n = 40
    o = np.full(n, 120.0, dtype=float)
    o[11] = 100.0   # entry open
    o[16] = 108.0   # flip open (bid=108, ask=110)
    o[31] = 121.0   # scheduled exit open
    sp = np.zeros(n)
    sp[16] = 2.0    # ask=110 at flip
    z = np.full(n, 1.0)
    z[10:] = 2.5    # positive extreme at close 10 => enter short at open 11
    z[15] = 1.5
    z[16] = 2.5     # same-direction repeat at close 16 => flip at open 17? No: signal consumed at i-1=16 means open i=17
    # We want flip at open 16? Then repeat signal must be at close 15.
    # Let's set up carefully:
    # entry signal at close 10 => open 11
    # repeat signal at close 15 => flip at open 16
    z = np.full(n, 1.0)
    z[10] = 2.5
    z[11:15] = 1.5
    z[15] = 2.5
    dates = pd.Series(pd.date_range("2000-01-01", periods=n, freq="D"))
    fills, parents, signals, _ = run_c_series(o, o.copy(), sp, dates, z, np.full(n, 2), np.full(n, 2), "XX")

    p = parents.iloc[0]
    assert p.flipped == True
    assert p.signal_bar == 10 and p.entry_bar == 11 and p.scheduled_exit_bar == 31
    assert p.repeat_bar == 15 and p.flip_execution_bar == 16
    assert len(fills) == 4
    f = fills.reset_index(drop=True)
    # entry: short at bid 100, qty 0.01
    assert f.loc[0, "leg"] == "entry" and f.loc[0, "side"] == "sell"
    assert f.loc[0, "bar"] == 11 and f.loc[0, "price"] == pytest.approx(100.0)
    assert f.loc[0, "qty"] == pytest.approx(-0.01)
    # flip close: buy to cover at ask 110
    assert f.loc[1, "leg"] == "flip_close" and f.loc[1, "side"] == "buy"
    assert f.loc[1, "bar"] == 16 and f.loc[1, "price"] == pytest.approx(110.0)
    assert f.loc[1, "qty"] == pytest.approx(0.01)
    assert f.loc[1, "equity_after"] == pytest.approx(0.90)
    assert f.loc[1, "post_close_equity"] == pytest.approx(0.90)
    # flip open: buy to open long momentum at ask 110, qty 0.90/110
    assert f.loc[2, "leg"] == "flip_open" and f.loc[2, "side"] == "buy"
    assert f.loc[2, "bar"] == 16 and f.loc[2, "price"] == pytest.approx(110.0)
    assert f.loc[2, "qty"] == pytest.approx(0.90 / 110.0)
    assert f.loc[2, "momentum_sizing_price"] == pytest.approx(110.0)
    assert f.loc[2, "post_close_equity"] == pytest.approx(0.90)
    # exit: sell long at bid 121
    assert f.loc[3, "leg"] == "exit" and f.loc[3, "side"] == "sell"
    assert f.loc[3, "bar"] == 31 and f.loc[3, "price"] == pytest.approx(121.0)
    assert f.loc[3, "qty"] == pytest.approx(-0.90 / 110.0)
    assert p.return_pct == pytest.approx(-1.0)
    assert f.loc[3, "equity_after"] == pytest.approx(0.99)
    # parent IDs / order IDs
    assert list(f["parent"]) == [1, 1, 1, 1]
    assert f.loc[1, "order_id"] != f.loc[2, "order_id"]
    assert all(oid.startswith("P1-") for oid in f["order_id"])


def test_long_to_short_flip_hand_calculated():
    # Enter long at ask 100. Flip open bid/ask 110/113. Sell 0.01@110 => equity 1.10.
    # Open short 0.01@110. Cover at final ask 99. Final equity 1.21, +21%.
    n = 40
    o = np.full(n, 120.0, dtype=float)
    o[11] = 99.0    # entry: ask = 99+1 = 100
    o[16] = 110.0   # flip: bid 110, ask 113
    o[31] = 97.0    # exit: ask = 97+2 = 99
    sp = np.full(n, 2.0)
    sp[11] = 1.0    # entry ask 100
    sp[16] = 3.0    # flip ask 113, bid 110
    sp[31] = 2.0    # exit ask 99
    z = np.full(n, -1.0)
    z[10] = -2.5
    z[11:15] = -1.5
    z[15] = -2.5
    dates = pd.Series(pd.date_range("2000-01-01", periods=n, freq="D"))
    fills, parents, _, _ = run_c_series(o, o.copy(), sp, dates, z, np.full(n, 2), np.full(n, 2), "XX")

    p = parents.iloc[0]
    assert p.flipped == True
    f = fills.reset_index(drop=True)
    assert f.loc[0, "leg"] == "entry" and f.loc[0, "side"] == "buy"
    assert f.loc[0, "bar"] == 11 and f.loc[0, "price"] == pytest.approx(100.0)
    assert f.loc[0, "qty"] == pytest.approx(0.01)

    assert f.loc[1, "leg"] == "flip_close" and f.loc[1, "side"] == "sell"
    assert f.loc[1, "bar"] == 16 and f.loc[1, "price"] == pytest.approx(110.0)
    assert f.loc[1, "qty"] == pytest.approx(-0.01)
    assert f.loc[1, "equity_after"] == pytest.approx(1.10)
    assert f.loc[1, "post_close_equity"] == pytest.approx(1.10)

    assert f.loc[2, "leg"] == "flip_open" and f.loc[2, "side"] == "sell"
    assert f.loc[2, "bar"] == 16 and f.loc[2, "price"] == pytest.approx(110.0)
    assert f.loc[2, "qty"] == pytest.approx(-0.01)  # 1.10/110 = 0.01
    assert f.loc[2, "momentum_sizing_price"] == pytest.approx(110.0)

    assert f.loc[3, "leg"] == "exit" and f.loc[3, "side"] == "buy"
    assert f.loc[3, "bar"] == 31 and f.loc[3, "price"] == pytest.approx(99.0)
    assert f.loc[3, "qty"] == pytest.approx(0.01)
    assert f.loc[3, "equity_after"] == pytest.approx(1.21)
    assert p.return_pct == pytest.approx(21.0)
    assert list(f["parent"]) == [1, 1, 1, 1]


def test_no_repeat_a_and_c_identical():
    n = 40
    spreads = np.full(n, 0.3)
    spreads[11], spreads[31] = 0.9, 0.1
    z = np.full(n, -2.5)
    z[:10] = -1.0
    o, c, sp, dates, z, er_t, vol_t = _series(n, z, spreads=spreads)
    a_f, a_p = run_a_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    c_f, c_p, _, _ = run_c_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    a_comp = [(r.leg, r.bar, r.side, r.qty, r.price) for r in a_f.itertuples()]
    c_comp = [(r.leg, r.bar, r.side, r.qty, r.price) for r in c_f.itertuples()]
    assert a_comp == c_comp
    assert c_p.iloc[0].return_pct == pytest.approx(a_p.iloc[0].return_pct)
    assert c_p.iloc[0].flipped == False


def test_opposite_or_out_of_regime_cannot_flip():
    # opposite direction
    n = 40
    z = np.full(n, 2.5)
    z[:10] = -1.0
    z[10] = -2.5
    z[11:15] = 1.5
    z[15] = 2.5  # opposite-direction crossing while long reversal
    fills, parents, signals, _ = _run(n, z)
    assert len(parents) == 1 and parents.iloc[0].flipped == False
    assert len(fills) == 2
    s = signals.set_index("signal_bar").loc[15]
    assert s["disposition"] == "blocked_opposite"

    # out of regime
    n = 40
    z = np.full(n, -2.5)
    z[:10] = -1.0
    z[10:20] = -2.5
    z[19] = -1.5
    z[20] = -2.5
    er_t = np.full(n, 2); er_t[20] = 0
    _, parents, signals, _ = _run(n, z, er_t=er_t)
    assert parents.iloc[0].flipped == False and len(parents) == 1
    assert signals.set_index("signal_bar").loc[20, "disposition"] == "blocked_regime"


def test_crossing_during_momentum_cannot_flip_or_create_parent():
    n = 60
    z = np.full(n, -1.0)
    z[10] = -2.5
    z[11:15] = -1.5
    z[15] = -2.5   # flip at open 16
    z[18] = -1.5; z[19] = -2.5  # another same-dir during momentum - must be blocked
    z[25] = 2.5    # opposite direction during momentum
    fills, parents, signals, _ = _run(n, z)
    assert len(parents) == 1
    p = parents.iloc[0]
    assert p.flipped == True
    assert p.repeat_bar == 15
    assert len(fills) == 4  # no second flip
    sig = signals.set_index("signal_bar")
    assert sig.loc[19, "disposition"] == "blocked_momentum_repeat"
    assert sig.loc[25, "disposition"] == "blocked_momentum_opposite"


def test_b_plus_20_cannot_flip_but_can_open_fresh_parent_after_liquidation():
    # signal at close 10 => entry 11, scheduled 31
    # crossing at close 30 (b+20) would mean flip at open 31 which is NOT < sched (31 < 31 false)
    # so cannot flip; scheduled liquidation executes first at open 31, then fresh parent enters at same open.
    n = 70
    z = np.full(n, -2.5)
    z[:10] = -1.0
    z[10] = -2.5
    z[11:30] = -1.5
    z[30] = -2.5  # b+20 crossing
    fills, parents, signals, _ = _run(n, z)

    assert len(parents) == 2
    first, second = parents.itertuples()
    assert first.signal_bar == 10 and first.exit_bar == 31 and first.exit_reason == "scheduled"
    assert first.flipped == False  # no flip on expiring parent
    assert pd.isna(first.repeat_bar)
    assert second.signal_bar == 30 and second.entry_bar == 31
    # ordering: close first parent at 31, then open second at 31 (close-before-open)
    bars_legs = [(r.parent, r.leg, r.bar) for r in fills.itertuples()]
    assert bars_legs[:4] == [(1, "entry", 11), (1, "exit", 31), (2, "entry", 31), (2, "exit", 51)]
    # the crossing became a fresh entry after liquidation
    sig = signals.set_index("signal_bar")
    assert sig.loc[30, "disposition"] == "entered"
    assert sig.loc[30, "parent"] == 2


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
    base_f, base_p, base_s, _ = run_c_series(o, c, sp, dates, z, er_t, vol_t, "XX")
    cutoff = 36
    z2, o2, sp2 = z.copy(), o.copy(), sp.copy()
    z2[cutoff:] = np.where(np.arange(cutoff, n) % 2, 3.0, -3.0)
    o2[cutoff:] += 50.0
    sp2[cutoff:] = 2.0
    mut_f, mut_p, mut_s, _ = run_c_series(o2, c, sp2, dates, z2, er_t, vol_t, "XX")

    bfp = base_p[base_p.exit_bar < cutoff].reset_index(drop=True)
    mfp = mut_p[mut_p.exit_bar < cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(bfp, mfp)
    bf = base_f[base_f["bar"] < cutoff].reset_index(drop=True)
    mf = mut_f[mut_f["bar"] < cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(bf, mf)
    bs = base_s[base_s["signal_bar"] < cutoff].reset_index(drop=True)
    ms = mut_s[mut_s["signal_bar"] < cutoff].reset_index(drop=True)
    pd.testing.assert_frame_equal(bs, ms)
    # final exit quote may change final P&L: mutate only after scheduled exit and assert difference possible
    # (not required to differ, just allowed) - we checked earlier rows identical.

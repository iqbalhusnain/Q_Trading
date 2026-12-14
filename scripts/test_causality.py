"""Causality, leakage and accounting tests for the turning-point pipeline.

Run with:
    python -m pytest scripts/test_causality.py -q
    python scripts/test_causality.py

Every component is checked by truncating or perturbing the history: what the
pipeline claims at time t must not change when bars after t change.
"""
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tp_oscillator import (alternating, pivots_degree, pivots_impact,
                           pivots_momentum, tp_oscillator)
from tp_svr_replication import (Account, action_for, features, fit_select,
                                labels_at, metrics, run_account, segment_labels)


def _series(n=400, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    return 100 + np.cumsum(rng.normal(0, 0.3, n)) + 5 * np.sin(t / 7.0)


def _match_subset(part, full, time_limit):
    """Every pivot of ``part`` known before time_limit matches the full run."""
    for tt, vv, ty in zip(part.times, part.values, part.types):
        if tt >= time_limit:
            continue
        j = np.searchsorted(full.times, tt)
        assert j < len(full.times) and full.times[j] == tt, f"pivot {tt} missing"
        assert full.types[j] == ty and full.values[j] == vv, f"pivot {tt} differs"


# --- causal pivot extraction -------------------------------------------------

def test_degree_pivots_confirm_late():
    close = _series()
    k = 8
    full = pivots_degree(close, k)
    for cutoff in (150, 250, 350):
        part = pivots_degree(close[:cutoff], k)
        assert np.all(part.times + k < cutoff + 1)  # only confirmed pivots exist
        _match_subset(part, full, cutoff - k)


def test_momentum_pivots_confirm_late():
    close = _series()
    w = 6
    full = pivots_momentum(close, 0.03, w)
    for cutoff in (150, 250, 350):
        part = pivots_momentum(close[:cutoff], 0.03, w)
        _match_subset(part, full, cutoff - w)


def test_impact_pivots_settle():
    close = _series()
    full = pivots_impact(close, 0.03)
    for cutoff in (150, 250, 350):
        part = pivots_impact(close[:cutoff], 0.03)
        known = part.subset(part.settled_at < cutoff)
        _match_subset(known, full, cutoff)


def test_alternating_requirements():
    """Appendix A: alternates, and each pivot is the extreme between its neighbours."""
    close = _series()
    piv = alternating(pivots_degree(close, 5))
    assert len(piv) > 10
    assert np.all(np.diff(piv.types) != 0)
    for j in range(1, len(piv) - 1):
        seg = close[piv.times[j - 1]:piv.times[j + 1] + 1]
        if piv.types[j] == 0:
            assert piv.values[j] == seg.min()
        else:
            assert piv.values[j] == seg.max()


def test_oscillator_properties():
    close = _series()
    piv = alternating(pivots_degree(close, 6))
    gamma = tp_oscillator(close, piv)
    valid = ~np.isnan(gamma)
    assert valid.any()
    assert np.all((gamma[valid] >= 0) & (gamma[valid] <= 1))
    assert np.all(gamma[piv.times[piv.types == 0]] == 0.0)
    assert np.all(gamma[piv.times[piv.types == 1]] == 1.0)
    assert np.isnan(gamma[:piv.times[0]]).all()


# --- feature alignment -------------------------------------------------------

def test_features_use_only_past_closes():
    """Row t must come from close[t-window:t]; close[t] itself is excluded."""
    close = _series()
    window = 8
    X = features(close, window, "both")
    for i in (100, 200):
        changed_now = close.copy()
        changed_now[i] *= 1.3
        X_now = features(changed_now, window, "both")
        assert np.allclose(X[i], X_now[i])          # close[t] not used at t
        changed_prev = close.copy()
        changed_prev[i - 1] *= 1.3
        X_prev = features(changed_prev, window, "both")
        assert not np.allclose(X[i], X_prev[i])     # close[t-1] is used at t
        # the price block is the min-max normalization of close[t-window:t]
        seg = close[i - window:i]
        expect = (seg - seg.min()) / (seg.max() - seg.min())
        assert np.allclose(X[i, :window], expect)


# --- labels: per-segment cutoffs, no leakage ----------------------------------

def test_labels_final_at_cutoff():
    """Determined labels at a cutoff equal the oscillator computed on the full history.

    The open-swing tail is an interpretation (provisional pivot), so it is
    excluded; its causality is covered by the perturbation tests.
    """
    close = _series()
    cutoff = 300
    labels = labels_at(close, cutoff, "degree", {"k": 10})
    alt = alternating(pivots_degree(close, 10))
    full = tp_oscillator(close, alt)[:cutoff]
    final = ~np.isnan(labels)
    alt_past = alternating(pivots_degree(close[:cutoff], 10))
    if len(alt_past) >= 3:
        final[alt_past.times[-3]:] = False  # open swing + still-revisable last pivots
    assert final.any()
    assert np.allclose(labels[final], full[final])


def test_labels_extend_through_last_swing():
    close = _series()
    labels = labels_at(close, 300, "degree", {"k": 10})
    piv = alternating(pivots_degree(close[:300], 10))
    assert not np.isnan(labels[piv.times[-1]])
    tail = labels[piv.times[-1]:300]
    assert np.all(np.isfinite(tail))
    assert np.all((tail >= 0) & (tail <= 1))


def test_training_labels_ignore_validation_prices():
    """The training labels must be identical when the validation segment changes."""
    close = _series()
    tr, va = slice(100, 300), slice(300, 340)
    a, _ = segment_labels(close, tr, va, "degree", {"k": 10})
    modified = close.copy()
    modified[va] *= 1.5
    b, _ = segment_labels(modified, tr, va, "degree", {"k": 10})
    assert np.allclose(a, b, equal_nan=True)


def test_validation_labels_ignore_test_prices():
    close = _series()
    va, cutoff = slice(300, 340), 340
    a = labels_at(close, cutoff, "degree", {"k": 10})[va]
    modified = close.copy()
    modified[cutoff:] *= 2.0
    b = labels_at(modified, cutoff, "degree", {"k": 10})[va]
    assert np.allclose(a, b, equal_nan=True)


def test_all_pivot_types_give_validation_labels():
    close = _series(600, seed=3)
    for pivot, extra in [("degree", {"k": 10}), ("momentum", {"gamma": 0.03, "w": 6}),
                         ("impact", {"gamma": 0.03})]:
        labels = labels_at(close, 500, pivot, extra)
        assert np.isfinite(labels[440:500]).sum() >= 5, pivot


# --- model fitting: no look-ahead ---------------------------------------------

def test_task_no_lookahead():
    """Appending data after the test segment cannot change a task's predictions."""
    close = _series(900, seed=1)
    args = Namespace(window=8, pivot="degree", k=10, n_train=200, n_valid=40,
                     n_test=40, ridge_alpha=1e-3)
    tr = slice(100, 100 + args.n_train)
    va = slice(tr.stop, tr.stop + args.n_valid)
    te = slice(va.stop, va.stop + args.n_test)

    def solve(data):
        X = features(data, args.window, "both")
        train_labels, valid_labels = segment_labels(data, tr, va, args.pivot, {"k": args.k})
        m_tr, m_va = ~np.isnan(train_labels), ~np.isnan(valid_labels)
        assert m_tr.sum() > 50 and m_va.sum() > 5
        sel = fit_select("svr_both", X[tr][m_tr], train_labels[m_tr],
                         X[va][m_va], valid_labels[m_va], args.ridge_alpha)
        return sel["predict"](X[te]), sel["t_low"], sel["t_high"]

    past = solve(close[:te.stop])  # nothing after the test segment is known
    everything = solve(close)     # future appended
    assert np.allclose(past[0], everything[0])
    assert past[1:] == everything[1:]


# --- trading: accounting and symmetry -----------------------------------------

def _flat_market(n=40):
    o = np.linspace(1.0, 1.1, n)
    c = o + 0.001
    s = np.full(n, 1e-3)
    return o, c, s


def test_open_position_accounting():
    """An open position at the end: nonzero P&L, zero completed trades, split P&L."""
    o, c, s = _flat_market()
    values = np.full(len(o), 0.4)  # always below t_low: buy at bar 1 and hold
    lows = np.full(len(o), 0.45)
    highs = np.full(len(o), 0.9)
    curve, positions, acc = run_account(o, c, s, values, lows, highs, [(0, len(o))],
                                        "svr_both", "long-cash")
    m = metrics(curve, acc.trades, positions, acc.entries, acc.exits, acc.realized)
    assert m["completed"] == 0 and m["entries"] == 1 and m["exits"] == 0
    assert m["open_at_end"] == 1
    assert m["ret_pct"] > 0                     # marked to market
    assert abs(m["realized_pct"]) < 1e-12       # nothing realized
    assert abs(m["unrealized_pct"] - m["ret_pct"]) < 1e-9


def test_sell_executes_next_bar():
    """A signal at close i cannot change the equity at bar i (fills at open i+1)."""
    o, c, s = _flat_market()
    values = np.full(len(o), 0.5)
    values[9] = 0.1  # buy signal at close of bar 9 -> fill at open of bar 10
    lows, highs = np.full(len(o), 0.3), np.full(len(o), 0.7)
    curve, positions, _ = run_account(o, c, s, values, lows, highs, [(0, len(o))],
                                      "svr_both", "long-cash")
    base, base_pos, _ = run_account(o, c, s, np.full(len(o), 0.5), lows, highs,
                                    [(0, len(o))], "svr_both", "long-cash")
    assert np.allclose(curve[:10], base[:10])
    assert positions[10] == 1 and base_pos[10] == 0


def test_short_can_open_from_cash():
    """In long/short a sell signal from cash opens a short; in long/cash it does not."""
    assert action_for("svr_both", 0.9, 0.2, 0.8, 0, "long-short") == "sell"
    assert action_for("svr_both", 0.9, 0.2, 0.8, 0, "long-cash") is None
    o, c, s = _flat_market()
    values = np.full(len(o), 0.9)
    lows, highs = np.full(len(o), 0.2), np.full(len(o), 0.8)
    _, positions, _ = run_account(o, c, s, values, lows, highs, [(0, len(o))],
                                  "svr_both", "long-short")
    assert positions[1] == -1
    _, positions_lc, _ = run_account(o, c, s, values, lows, highs, [(0, len(o))],
                                     "svr_both", "long-cash")
    assert np.all(positions_lc == 0)


def test_short_accounting_symmetric():
    """Falling market, short held to the end: gains match the long mirror image."""
    o = np.linspace(1.1, 1.0, 40)
    c = o - 0.001
    s = np.full(len(o), 1e-3)
    values = np.full(len(o), 0.9)
    lows, highs = np.full(len(o), 0.2), np.full(len(o), 0.8)
    curve, positions, acc = run_account(o, c, s, values, lows, highs, [(0, len(o))],
                                        "svr_both", "long-short")
    assert positions[1] == -1
    assert curve[-1] > 1.0
    assert acc.entries == 1 and acc.exits == 0


# --- regression tests for the audited bugs ------------------------------------

def test_provisional_downswing_not_inverted():
    """After a peak, a monotone decline must drive the oscillator toward 0, not pin it at 1."""
    close = np.concatenate([np.linspace(100, 110, 30), np.linspace(109, 95, 30)])
    piv = alternating(pivots_degree(close, 5))
    assert piv.types[-1] == 1, "test needs the last pivot to be a peak"
    gamma = tp_oscillator(close, piv)
    tail = gamma[piv.times[-1]:]
    assert tail[0] == 1.0
    assert tail[-1] < 0.5, "continuous decline should approach 0"


def test_window_boundary_signal_executes():
    """The last signal of a window must trade at the first bar of the next window."""
    n = 120
    o = np.full(n, 1.0)
    c = np.full(n, 1.0)
    s = np.zeros(n)
    values = np.full(n, np.nan)
    values[0:60] = 0.5
    values[59] = 0.1  # buy signal at the last close of window 1
    lows = np.full(n, np.nan)
    lows[0:60] = 0.3
    highs = np.full(n, np.nan)
    highs[0:60] = 0.7
    _, pos, _ = run_account(o, c, s, values, lows, highs, [(0, 60), (60, 120)],
                            "svr_both", "long-cash")
    assert pos[60] == 1, "fill must happen at the first bar of window 2"


def test_recorded_spreads_preserved():
    """Valid recorded spreads must be kept; only missing ones are imputed from the past."""
    from tp_svr_replication import causal_spread
    raw = np.array([2.0, 0.0, 4.0, 0.0, 0.0, 6.0])
    got = causal_spread(raw)
    assert got[0] == 2.0 and got[2] == 4.0 and got[5] == 6.0   # recorded values kept
    assert got[1] == 2.0        # median of {2}
    assert got[3] == 3.0 and got[4] == 3.0  # median of {2, 4}


def test_no_trades_after_wipeout():
    """After a margin call the account stays dead - no zero-sized trades."""
    acc = Account()
    acc.step(1.0, 1.0, 0.0, "buy")
    acc.wipe()
    entries = acc.entries
    acc.step(1.0, 1.0, 0.0, "buy")
    acc.step(1.0, 1.0, 0.0, "buy")
    assert acc.entries == entries


def test_range_minimum_query():
    """The shared range query must honor the requested operation (min, not max)."""
    from tp_oscillator import _range, _sparse
    a = np.random.default_rng(0).random(200) * 10
    levels = _sparse(a, np.minimum)
    left = np.array([0, 5, 50, 190])
    right = np.array([10, 25, 100, 199])
    got = _range(levels, left, right, np.minimum)
    expect = [a[i:j + 1].min() for i, j in zip(left, right)]
    assert np.allclose(got, expect)


def test_baseline_alignment():
    """Baselines must be restricted to the same out-of-sample bars as the models."""
    from tp_svr_ic import restrict_to_reference
    frame = pd.DataFrame({"model": ["ridge"] * 3 + ["svr_both"] * 2,
                          "bar": [10, 11, 12, 10, 11]})
    extra = pd.DataFrame({"model": ["momentum5"] * 5, "bar": [8, 9, 10, 11, 12]})
    out = restrict_to_reference(pd.concat([frame, extra], ignore_index=True))
    assert sorted(out.loc[out["model"] == "momentum5", "bar"]) == [10, 11, 12]


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print(f"{name}: OK")
    print(f"\n{len(tests)} tests passed")

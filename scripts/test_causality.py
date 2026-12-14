"""Causality tests for the turning-point pipeline.

Run with:
    python -m pytest scripts/test_causality.py -q
    python scripts/test_causality.py

Every component is checked by truncating the history: what the pipeline claims
at time t must not change when bars after t are appended.
"""
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tp_oscillator import (alternating, pivots_degree, pivots_impact,
                           pivots_momentum, tp_oscillator)
from tp_svr_replication import features, fit_select, labels_at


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


def test_features_causal():
    close = _series()
    X = features(close, 8, "both")
    for i in (100, 200, 350):
        Xp = features(close[:i + 1], 8, "both")
        assert np.allclose(X[i], Xp[i])


def test_labels_final_at_cutoff():
    """Labels kept at a cutoff equal the oscillator computed on the full history."""
    close = _series()
    cutoff = 300
    labels = labels_at(close, cutoff, "degree", {"k": 10})
    full = tp_oscillator(close, alternating(pivots_degree(close, 10)))[:cutoff]
    final = ~np.isnan(labels)
    assert final.any()
    assert np.allclose(labels[final], full[final])


def test_labels_stop_before_guard():
    close = _series()
    cutoff, k = 300, 10
    labels = labels_at(close, cutoff, "degree", {"k": k})
    assert np.isnan(labels[cutoff - k:]).all()


def test_task_no_lookahead():
    """Appending data after the test segment cannot change a task's predictions."""
    close = _series(900, seed=1)
    args = Namespace(window=8, pivot="degree", k=10, impact_guard=250,
                     n_train=200, n_valid=40, n_test=40, ridge_alpha=1e-3)
    tr = slice(100, 100 + args.n_train)
    va = slice(tr.stop, tr.stop + args.n_valid)
    te = slice(va.stop, va.stop + args.n_test)

    def solve(data):
        X = features(data, args.window, "both")
        labels = labels_at(data, te.start, args.pivot, {"k": args.k})
        m_tr, m_va = ~np.isnan(labels[tr]), ~np.isnan(labels[va])
        assert m_tr.sum() > 50 and m_va.sum() > 5
        sel = fit_select("svr_both", X[tr][m_tr], labels[tr][m_tr],
                         X[va][m_va], labels[va][m_va], args.ridge_alpha)
        return sel["predict"](X[te]), sel["t_low"], sel["t_high"]

    past = solve(close[:te.stop])  # nothing after the test segment is known
    everything = solve(close)     # future appended
    assert np.allclose(past[0], everything[0])
    assert past[1:] == everything[1:]


def test_trade_execution_lag():
    """A signal at close i cannot change the equity at bar i (fills at open i+1)."""
    from tp_svr_replication import simulate
    n = 60
    rng = np.random.default_rng(2)
    o = 1 + np.cumsum(rng.normal(0, 1e-3, n))
    c = o + rng.normal(0, 1e-4, n)
    s = np.full(n, 1e-4)
    pred = np.full(n, 0.5)
    pred2 = pred.copy()
    pred2[10] = 0.1  # buy signal at close of bar 10 -> fill at open of bar 11
    curve, _ = simulate(o, c, s, pred, 0.3, 0.7, "long-cash")
    curve2, trades2 = simulate(o, c, s, pred2, 0.3, 0.7, "long-cash")
    assert np.allclose(curve[:11], curve2[:11])
    assert len(trades2) >= len(simulate(o, c, s, pred, 0.3, 0.7, "long-cash")[1])
    assert not np.allclose(curve[11], curve2[11])


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print(f"{name}: OK")
    print(f"\n{len(tests)} tests passed")

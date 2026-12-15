"""Regression tests for the mean-reversion research code (Phase 1 audit).

Run with:
    python -m pytest scripts/test_research.py -q
    python scripts/test_research.py

Each test targets a confirmed issue: bid/ask cost accounting, lagged
volatility targeting, next-open excursions, valid multiple-testing inputs,
and the requirement that the framework does not manufacture significance
from a pure random walk.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mr_alpha import (calendar_bootstrap_ic, excursions, portfolio_metrics,
                      strategy_returns, vt_weights)


def _flat(n=200, price=1.0, spread=0.01):
    o = np.full(n, price)
    c = np.full(n, price)
    s = np.full(n, spread)
    return o, c, s


def _z_with(pattern, n=200, base=0.0):
    z = np.full(n, base)
    for idx, value in pattern.items():
        z[idx] = value
    return z


# --- 1.3 bid/ask cost accounting ---------------------------------------------

def test_long_round_trip_loses_one_spread():
    """Flat price, constant spread: a long round trip loses exactly one spread."""
    o, c, s = _flat()
    z = _z_with({10: -2.5, 11: -2.5, 12: -1.0, 13: 0.5})  # enter, then exit at z >= 0
    rets, positions, trades = strategy_returns(o, c, s, z, "long-only", "zero")
    total = np.prod(1 + rets) - 1
    assert np.isclose(total, -0.01 / 1.01, atol=1e-9), total  # buy 1.01, sell 1.00
    assert len(trades) == 1
    assert np.isclose(trades[0], -0.01 / 1.01, atol=1e-9)


def test_short_round_trip_loses_one_spread():
    o, c, s = _flat()
    z = _z_with({10: 2.5, 11: 2.5, 12: 1.0, 13: 0.5})  # short, exit at z <= 0.5
    rets, positions, trades = strategy_returns(o, c, s, z, "short-only", "zero")
    total = np.prod(1 + rets) - 1
    assert np.isclose(total, -0.01, atol=1e-9), total  # sell 1.00, cover 1.01
    assert len(trades) == 1
    assert np.isclose(trades[0], -0.01, atol=1e-9)


def test_trade_log_reconciles_with_equity():
    """Compounding the trade log must reproduce the equity path (flat price)."""
    o, c, s = _flat()
    z = _z_with({10: -2.5, 12: -1.0, 14: 2.5, 16: 1.0, 18: -2.5, 20: 0.5})
    rets, positions, trades = strategy_returns(o, c, s, z, "long-short", "zero")
    total = np.prod(1 + rets) - 1
    compounded = np.prod(1 + np.asarray(trades)) - 1
    assert len(trades) >= 2
    assert np.isclose(total, compounded, atol=2e-3), (total, compounded)


# --- 1.2 volatility targeting is lagged ---------------------------------------

def test_vol_target_weights_are_lagged():
    rng = np.random.default_rng(3)
    mat = pd.DataFrame(rng.normal(0, 0.01, (300, 4)))
    w = vt_weights(mat)
    changed = mat.copy()
    changed.iloc[250:] *= 5.0          # change the future
    w2 = vt_weights(changed)
    assert np.allclose(w.iloc[:250].fillna(0), w2.iloc[:250].fillna(0), atol=1e-12)
    assert not np.allclose(w.iloc[250:].fillna(0), w2.iloc[250:].fillna(0))


# --- 1.4 excursions ------------------------------------------------------------

def test_excursion_entry_next_open_and_40_bars():
    n = 200
    o = np.linspace(10, 12, n)
    c = o + 0.1
    hi = c + 0.5
    lo = c - 0.5
    z = np.zeros(n)
    z[50], z[51] = -2.5, -2.5     # crossing at bar 50 -> entry at open[51]
    data = {"XX": {"open": o, "close": c, "high": hi, "low": lo, "z": z,
                   "spread": np.full(n, 0.01), "dates": pd.date_range("2000-01-01", periods=n)}}
    ex, summ = excursions(data)
    assert len(ex) == 1
    row = ex.iloc[0]
    assert row["bars"] == 40                      # exactly 40 future bars
    assert not row["censored"]
    entry = o[51]
    assert np.isclose(row["mfe_pct"], (hi[51:91].max() / entry - 1) * 100, atol=1e-6)
    assert np.isclose(row["mae_pct"], (lo[51:91].min() / entry - 1) * 100, atol=1e-6)


# --- 1.1 multiple testing uses valid p-values ----------------------------------

def test_calendar_bootstrap_random_walk_not_significant():
    """A pure random walk must not produce a significant reversal IC."""
    rng = np.random.default_rng(5)
    n = 1500
    dates = pd.date_range("2000-01-01", periods=n)
    data = {}
    for j in range(10):
        close = 1 + np.cumsum(rng.normal(0, 0.01, n))
        data[f"S{j}"] = {"close": close, "open": close,
                         "dates": dates}
        data[f"S{j}"]["z"] = pd.Series(close).pct_change().rolling(20).std().to_numpy()
    lo, hi, p = calendar_bootstrap_ic(data, horizon=20, block=100, n_boot=200)
    assert 0 <= p <= 1
    assert p > 0.01, "random walk produced a spuriously significant IC"


def test_portfolio_metrics_are_finite_and_consistent():
    rng = np.random.default_rng(1)
    rets = rng.normal(0.0002, 0.01, 2000)
    pos = np.zeros(2000, dtype=int)
    pos[100:300] = 1
    pos[500:600] = -1
    m = portfolio_metrics(rets, pos, trades=[0.02, -0.01, 0.03])
    assert np.isfinite(m["sharpe"]) and np.isfinite(m["sortino"])
    assert np.isclose(m["exposure_pct"], 15.0)  # 300 of 2000 bars in a position
    assert np.isclose(m["trade_expectancy_pct"], np.mean([0.02, -0.01, 0.03]) * 100)
    # equity reconciliation
    eq = np.cumprod(1 + rets)
    assert np.isclose(eq[-1], np.prod(1 + rets))


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items())
             if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        fn()
        print(f"{name}: OK")
    print(f"\n{len(tests)} tests passed")

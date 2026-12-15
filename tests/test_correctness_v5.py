"""Regression tests for the v5 correctness audit.

Run: python -m pytest tests/test_correctness_v5.py -q
Synthetic data only - no broker data needed.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from abc_correctness import (bh, cluster_bootstrap, observed_estimate,
                             reference_leg, summarize_bootstrap, tail_metrics)


def _book(n=40, spread=0.01, slope=0.0):
    o = 1.0 + slope * np.arange(n)
    return o, np.full(n, spread)


# --- reference engine ---------------------------------------------------------

def test_long_round_trip_pays_entry_spread():
    o, sp = _book()
    assert math.isclose(reference_leg(o, sp, 5, 9, +1), 1.0 / 1.01 - 1, rel_tol=1e-12)


def test_short_round_trip_pays_exit_spread():
    o, sp = _book()
    assert math.isclose(reference_leg(o, sp, 5, 9, -1), -0.01, rel_tol=1e-12)


def test_long_profits_when_price_rises():
    o, sp = _book(slope=0.01)
    assert reference_leg(o, sp, 5, 20, +1) > 0


def test_short_loses_when_price_rises():
    o, sp = _book(slope=0.01)
    assert reference_leg(o, sp, 5, 20, -1) < 0


def test_short_profits_when_price_falls():
    o, sp = _book(slope=-0.01)
    assert reference_leg(o, sp, 5, 20, -1) > 0


def test_different_entry_and_exit_spreads():
    o, _ = _book()
    sp = np.linspace(0.005, 0.05, len(o))
    long_ret = reference_leg(o, sp, 5, 9, +1)
    assert math.isclose(long_ret, 1.0 / (1.0 + sp[5]) - 1, rel_tol=1e-12)
    short_ret = reference_leg(o, sp, 5, 9, -1)
    assert math.isclose(short_ret, -sp[9] / 1.0, rel_tol=1e-12)


def test_zero_spread_long_and_short_are_symmetric():
    o, _ = _book()
    sp = np.zeros(len(o))
    assert math.isclose(reference_leg(o, sp, 5, 9, +1), 0.0, abs_tol=1e-12)
    assert math.isclose(reference_leg(o, sp, 5, 9, -1), 0.0, abs_tol=1e-12)


# --- permutation invariants ---------------------------------------------------

def _durations(n=439, n_trigger=163, seed=0):
    rng = np.random.default_rng(seed)
    d = np.full(n, 20)
    d[:n_trigger] = rng.integers(1, 20, n_trigger)
    return d


def test_permutation_preserves_multiset():
    d = _durations()
    perm = np.random.default_rng(1).permutation(d)
    assert sorted(perm) == sorted(d)
    assert (perm == 20).sum() == (d == 20).sum()
    assert (perm < 20).sum() == (d < 20).sum()


def test_permutation_bounds():
    d = _durations()
    perm = np.random.default_rng(2).permutation(d)
    assert perm.min() >= 1 and perm.max() <= 20


def test_permutation_is_recipient_independent():
    """Production global permutation: non-triggered rows can receive early exits and
    triggered rows can receive full holds - no recipient-specific restriction."""
    from abc_closure import build_durations, permute_global
    df = pd.DataFrame({"bar": np.arange(439), "repeat_bar": np.nan})
    df.loc[:162, "repeat_bar"] = df.loc[:162, "bar"] + np.tile(np.arange(1, 20), 9)[:163]
    durations = build_durations(df)
    rng = np.random.default_rng(11)
    seen_early_on_late, seen_full_on_early = False, False
    for _ in range(200):
        perm = permute_global(durations, rng)
        assert sorted(perm) == sorted(durations)          # histogram preserved
        assert (perm < 20).sum() == 163                    # early-exit count preserved
        assert perm.sum() == durations.sum()               # position-bars preserved
        seen_early_on_late |= bool((perm[163:] < 20).any())
        seen_full_on_early |= bool((perm[:163] == 20).any())
    assert seen_early_on_late and seen_full_on_early


def test_seed_determinism():
    d = _durations()
    assert np.array_equal(np.random.default_rng(4).permutation(d),
                          np.random.default_rng(4).permutation(d))
    assert not np.array_equal(np.random.default_rng(4).permutation(d),
                              np.random.default_rng(5).permutation(d))


# --- statistics ---------------------------------------------------------------

def _frame():
    return pd.DataFrame({"symbol": ["A"] * 3 + ["B"] * 2,
                         "x": [1.0, 2.0, 3.0, 10.0, 12.0],
                         "y": [0.0] * 5})


def test_event_weighting_hand_calculated():
    df = _frame()
    assert math.isclose(observed_estimate(df, "x", "y", "event"), df["x"].mean())


def test_instrument_weighting_hand_calculated():
    df = _frame()
    expect = (df[df.symbol == "A"]["x"].mean() + df[df.symbol == "B"]["x"].mean()) / 2
    assert math.isclose(observed_estimate(df, "x", "y", "equal_instrument"), expect)


def test_weightings_differ_with_unequal_group_sizes():
    df = _frame()
    assert not math.isclose(observed_estimate(df, "x", "y", "event"),
                            observed_estimate(df, "x", "y", "equal_instrument"))


def test_identical_strategies_have_zero_difference():
    df = _frame()
    assert observed_estimate(df, "x", "x", "event") == 0.0


def test_point_estimate_seed_independent():
    df = _frame()
    a = cluster_bootstrap(df, "x", "y", "event", n_boot=50, seed=1)
    b = cluster_bootstrap(df, "x", "y", "event", n_boot=50, seed=2)
    obs = observed_estimate(df, "x", "y", "event")
    assert math.isclose(obs, df["x"].mean())  # estimate never comes from the bootstrap
    assert not np.array_equal(a, b)


def test_bh_known_example():
    q = bh([0.01, 0.02, 0.03, 0.04, 0.05])
    assert np.all(q >= np.array([0.01, 0.02, 0.03, 0.04, 0.05]))
    assert np.all(q <= 1.0)


def test_bootstrap_summary_ordering_and_nonzero_p():
    rng = np.random.default_rng(0)
    stats = rng.normal(0.1, 0.1, 1000)
    s = summarize_bootstrap(stats, observed=0.12)
    assert s["ci_low"] < s["ci_high"]
    assert 0 < s["p_two_sided"] <= 1
    assert s["observed"] == 0.12


def test_zero_variance_bootstrap():
    stats = np.zeros(100)
    s = summarize_bootstrap(stats, observed=0.0)
    assert s["boot_se"] == 0.0
    assert s["ci_low"] == 0.0 and s["ci_high"] == 0.0


# --- bankruptcy accounting ----------------------------------------------------

def test_bankruptcy_no_artificial_recovery():
    """After insolvency the equity must stay at its terminal mark, never recover."""
    from mr_alpha import strategy_returns
    n = 60
    o = np.concatenate([np.full(20, 100.0), np.linspace(100, 260, 40)])
    z = np.zeros(n)
    z[9] = z[10] = 2.5  # short signal against a rising price
    rets, pos, trades = strategy_returns(o, o.copy(), np.full(n, 0.1), z,
                                         "short-only", "max40")
    eq = np.cumprod(1 + rets)
    fail = np.flatnonzero(eq <= 0)
    assert len(fail) > 0, "the short should exhaust the account"
    i = fail[0]
    assert np.allclose(eq[i:], eq[i]), "artificial equity recovery after bankruptcy"
    assert (pos[i:] == 0).all(), "position reopened after bankruptcy"
    assert len(trades) >= 1, "terminal loss must be booked as a trade"


def test_bankruptcy_on_final_bar():
    from mr_alpha import strategy_returns
    n = 30
    o = np.concatenate([np.full(15, 100.0), np.linspace(100, 260, 15)])
    z = np.zeros(n)
    z[9] = z[10] = 2.5
    rets, pos, trades = strategy_returns(o, o.copy(), np.full(n, 0.1), z,
                                         "short-only", "max40")
    assert np.all(np.isfinite(rets)) and np.isfinite(np.cumprod(1 + rets)).all()


def test_legacy_recovery_fixture_detected():
    """The old defect (unused curve elements left at 1.0) must be detectable."""
    legacy = np.concatenate([np.linspace(1.0, 0.01, 10), np.ones(5)])
    legacy_rets = np.diff(legacy) / legacy[:-1]
    eq = np.cumprod(1 + np.r_[0.0, legacy_rets])
    assert (legacy_rets > 1).any(), "the fixture should contain an absurd recovery"
    assert not np.allclose(eq[10:], eq[9]), "the fixture should exhibit the recovery"


def test_nonbankrupt_control_unchanged():
    """A profitable long path must not be affected by the insolvency handling."""
    from mr_alpha import strategy_returns
    n = 60
    o = np.linspace(100, 120, n)
    z = np.zeros(n)
    z[9] = z[10] = -2.5  # long signal in a rising market
    rets, pos, trades = strategy_returns(o, o.copy(), np.full(n, 0.01), z,
                                         "long-only", "max40")
    assert (np.cumprod(1 + rets) > 0).all()
    assert pos.max() == 1


# --- tail metrics -------------------------------------------------------------

def test_tail_metrics_small_sample():
    m = tail_metrics([-3.0, -2.0, -1.0, 0.0, 1.0])
    assert m["worst"] == -3.0
    assert m["es95"] <= np.quantile([-3.0, -2.0, -1.0, 0.0, 1.0], 0.05) + 1e-12
    assert m["n"] == 5


def test_tail_metrics_repeated_tails():
    m = tail_metrics([-2.0] * 50 + [1.0] * 50)
    assert m["es95"] == -2.0
    assert m["es99"] == -2.0


def test_tail_metrics_ignores_missing():
    m = tail_metrics([1.0, np.nan, -1.0])
    assert m["n"] == 2

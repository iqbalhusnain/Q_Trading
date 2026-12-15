"""Regression tests for the causal randomized-exit engine (Assignment 1.2).

Run: python -m pytest tests/test_causal_engine_v5_2.py -q
Synthetic data only.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from abc_closure import MIN_HISTORY, causal_assignments, causal_history


def _data(n=1700, start="2000-01-01"):
    dates = pd.date_range(start, periods=n, freq="D")
    return {"dates": pd.Series(dates), "open": np.linspace(100, 120, n), "spread": np.full(n, 0.01)}


def _df(rows):
    return pd.DataFrame(rows, columns=["symbol", "bar", "repeat_bar"])


def test_scheduled_exit_uses_price_series_length():
    """The scheduled exit is bar+21, not an index near the start of history."""
    d = _data()
    assert len(d) < 321  # far fewer dictionary fields than bar indices
    df = _df([["XX", 300, np.nan]])
    _, stamps = causal_history(df, {"XX": d})
    assert stamps["scheduled_exit_ts"].iloc[0] == d["dates"][321]
    assert stamps["entry_ts"].iloc[0] == d["dates"][301]


def test_unresolved_history_excluded():
    d = _data()
    df = _df([["XX", 0, np.nan], ["XX", 10, np.nan], ["XX", 40, np.nan]])
    elig, _ = causal_history(df, {"XX": d})
    hist = dict((p, len(pr)) for p, pr in elig)
    assert hist[1] == 0          # A's exit (bar 21) is after B's entry (bar 11)
    assert hist[2] == 2         # both resolved before bar 41


def test_exact_timestamp_boundary_excluded():
    d = _data()
    # first opportunity: entry bar 1, scheduled exit bar 21
    # second enters exactly at bar 21 -> strict inequality excludes it
    df = _df([["XX", 0, np.nan], ["XX", 20, np.nan]])
    elig, stamps = causal_history(df, {"XX": d})
    hist = dict((p, len(pr)) for p, pr in elig)
    assert hist[1] == 0
    assert stamps["entry_ts"].iloc[1] == stamps["scheduled_exit_ts"].iloc[0]


def test_cross_instrument_calendar_order():
    x = _data(300, start="2000-01-01")
    y = _data(300, start="1990-01-01")
    df = _df([["XX", 50, np.nan], ["YY", 50, np.nan]])
    elig, stamps = causal_history(df, {"XX": x, "YY": y})
    hist = dict((p, len(pr)) for p, pr in elig)
    # YY is chronologically first despite identical local bar numbers
    assert hist[1] == 0 and hist[0] == 1


def test_zero_probability_history_still_assigns_full_hold():
    d = _data()
    rows = [["XX", i * 25, np.nan] for i in range(52)]
    rows.append(["XX", 52 * 25, 52 * 25 + 2])  # short actual future duration
    df = _df(rows)
    elig, _ = causal_history(df, {"XX": d})
    assign, probs = causal_assignments(elig, len(df), 500, seed=1)
    assert (probs["p_early"] == 0).all()
    assert (assign == 20).all()


def test_guaranteed_early_exit_history():
    d = _data()
    rows = [["XX", i * 25, i * 25 + 5] for i in range(51)]
    rows.append(["XX", 51 * 25, np.nan])
    df = _df(rows)
    elig, _ = causal_history(df, {"XX": d})
    assign, probs = causal_assignments(elig, len(df), 500, seed=2)
    last = len(df) - 1
    assert (probs["p_early"] == 1.0).all()
    assert set(np.unique(assign[:, last])) == {5}


def test_recipient_future_duration_not_used():
    d = _data()
    rows = [["XX", i * 25, i * 25 + (5 if i % 2 else 20)] for i in range(50)]
    rows.append(["XX", 50 * 25, 50 * 25 + 2])
    a, _ = causal_assignments(causal_history(_df(rows), {"XX": d})[0], len(rows), 300, seed=3)
    rows[-1][2] = 50 * 25 + 19  # change only the recipient's own future duration
    b, _ = causal_assignments(causal_history(_df(rows), {"XX": d})[0], len(rows), 300, seed=3)
    assert np.array_equal(a[:, -1], b[:, -1])


def test_minimum_history_boundary():
    d = _data(2000)
    for count, expected in [(49, 0), (50, 1), (51, 1)]:
        rows = [["XX", i * 25, np.nan] for i in range(count)]
        rows.append(["XX", count * 25, np.nan])
        elig, _ = causal_history(_df(rows), {"XX": d})
        assign, probs = causal_assignments(elig, len(rows), 50, seed=4)
        found = (probs["opportunity"] == count).sum() if "opportunity" in probs else 0
        assert found == expected, count


def test_simultaneous_entries_do_not_see_each_other():
    d = _data()
    df = _df([["XX", 0, np.nan], ["YY", 0, np.nan], ["XX", 30, np.nan]])
    elig, _ = causal_history(df, {"XX": d, "YY": d})
    hist = dict((p, len(pr)) for p, pr in elig)
    assert hist[0] == 0 and hist[1] == 0  # simultaneous entries
    assert hist[2] == 2


def test_valid_holding_durations():
    d = _data()
    rows = [["XX", i * 25, i * 25 + (i % 19 + 1)] for i in range(52)]
    df = _df(rows)
    elig, _ = causal_history(df, {"XX": d})
    assign, _ = causal_assignments(elig, len(df), 1000, seed=5)
    assert assign.min() >= 1 and assign.max() <= 20


def test_reproducible_assignments():
    d = _data()
    rows = [["XX", i * 25, i * 25 + (i % 19 + 1)] for i in range(52)]
    df = _df(rows)
    elig, _ = causal_history(df, {"XX": d})
    a, _ = causal_assignments(elig, len(df), 200, seed=7)
    b, _ = causal_assignments(elig, len(df), 200, seed=7)
    c, _ = causal_assignments(elig, len(df), 200, seed=8)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_incomplete_opportunity_rejected():
    d = _data(100)
    df = _df([["XX", 90, np.nan]])  # bar+21 beyond the data
    try:
        causal_history(df, {"XX": d})
        raised = False
    except ValueError:
        raised = True
    assert raised

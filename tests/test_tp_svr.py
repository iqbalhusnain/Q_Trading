"""Run from the repo root with python -m unittest discover -s tests."""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from backtest import run_backtest
from run_tp_svr import evaluate, prepare
from tp_svr import THRESHOLDS, best_thresholds, features, oscillator, walk_forward


def candles(n):
    t = np.arange(n)
    price = 100 + np.sin(0.6 * t) + np.cos(0.19 * t)
    return pd.DataFrame(dict(datetime=pd.bdate_range("2020-01-01", periods=n),
                             open=price + 0.1, close=price, spread=10))


SMALL = dict(train=70, validation=32, test=17, k=2, grid=((1, 1, 0.05), (1, 100, 0.1)))


class PaperTests(unittest.TestCase):
    def test_features_stop_before_label_and_are_scale_free(self):
        x = np.array([1, 2, 4, 3, 6, 8, 5, 9.])
        result = features(x, 4)
        self.assertTrue(np.isnan(result[:4]).all())
        np.testing.assert_allclose(result[4, :4], [0, 1/3, 1, 2/3])
        np.testing.assert_allclose(result, features(2*x, 4))
        x[4:] = 17
        np.testing.assert_array_equal(features(x, 4)[4], result[4])
        np.testing.assert_array_equal(features(np.ones(8), 4)[4:], 0)
        self.assertEqual(features(x, 4, fourier=False).shape, (8, 4))

    def test_strict_degree_pivots_and_unbracketed_bars(self):
        y = oscillator([4, 2, 3, 6, 4, 2, 4], k=1)
        np.testing.assert_allclose(y, [np.nan, 0, 0.25, 1, 0.5, 0, np.nan])
        self.assertTrue(np.isnan(oscillator([3, 1, 1, 4, 3], k=1)).all())

    def test_impact_stops_at_breach_and_momentum_needs_full_horizon(self):
        x = [105, 100, 101, 99, 104, 110, 106, 100, 104]
        y = oscillator(x, "impact", move=0.05)
        self.assertTrue(np.isnan(y[1]))  # 100 was broken before the rally
        self.assertEqual(y[3], 0)
        self.assertEqual(y[5], 1)
        y = oscillator(x, "momentum", move=0.05, horizon=2)
        self.assertTrue(np.isnan(y[7]))
        np.testing.assert_allclose(y[3:6], [0, 5/11, 1])

    def test_grid_matches_literal_piecewise_loss(self):
        y = np.array([0, 0, 1, 1, .3, .9, .5])
        p = np.array([.95, .1, .05, .55, .4, .8, .5])
        losses = []
        for i, low in enumerate(THRESHOLDS):
            for high in THRESHOLDS[i+1:]:
                error = 0
                for truth, pred in zip(y, p):
                    if (truth == 1 and pred < high) or (truth != 1 and pred > high):
                        error += (high - pred)**2
                    elif (truth == 0 and pred > low) or (truth != 0 and pred < low):
                        error += (low - pred)**2
                losses.append((np.sqrt(error / len(y)), low, high))
        np.testing.assert_allclose(best_thresholds(y, p), min(losses))

    def test_prefix_invariance_including_model_selection(self):
        df = candles(170)
        full, log = walk_forward(df, **SMALL)
        self.assertTrue((log.status == "ok").all())
        self.assertTrue(full.prediction.iloc[102:].notna().all())
        self.assertTrue(set(full.target) <= {0, 1})
        for end in (111, 119, 138):
            part, _ = walk_forward(df.iloc[:end], **SMALL)
            pd.testing.assert_frame_equal(full.iloc[:end], part)
        df.loc[102:, "close"] *= np.linspace(2, 3, len(df)-102)
        changed, log2 = walk_forward(df, **SMALL)
        pd.testing.assert_series_equal(log.iloc[0], log2.iloc[0])
        pd.testing.assert_frame_equal(full.iloc[:103], changed.iloc[:103])

    def test_no_pivots_keeps_entire_test_period_in_cash(self):
        df = candles(156)
        df["close"] = 100
        stats, folds, path = evaluate(df, "EURUSD", "D1", **SMALL)
        self.assertTrue((folds.status == "insufficient_pivots").all())
        self.assertEqual(len(path), len(df)-102)
        self.assertEqual(stats.fills.tolist(), [0, 1])
        self.assertEqual(stats.return_pct.iloc[0], 0)
        self.assertTrue(np.isnan(stats.sharpe.iloc[0]))

    def test_spreads_are_past_only_and_unsorted_data_rejected(self):
        df = candles(5)
        df["spread"] = [0, 8, 0, 100, 0]
        np.testing.assert_allclose(prepare(df).spread, [np.nan, 8, 8, 100, 54])
        np.testing.assert_allclose(prepare(df, 7).spread, [7, 8, 7, 100, 7])
        with self.assertRaises(ValueError):
            prepare(df.iloc[::-1])

    def test_next_open_spread_hold_exit_reinvest_and_fixed_units(self):
        df = candles(5)
        df["open"] = [9, 9, 11, 15, 19]
        df["close"] = [8, 11, 13, 17, 25]
        target = pd.Series([1, 1, 0, 1, 0])
        params = dict(point=0.1, initial_equity=100, bars_per_year=252)
        eq, stats = run_backtest(df, target, invest_all=True, **params)
        np.testing.assert_allclose(eq, [100, 110, 130, 150, 187.5])
        self.assertEqual(stats["trades"], 3)
        self.assertEqual(stats["costs"], 17.5)
        self.assertEqual(stats["buy_hold_pnl"], 150)
        fixed, _ = run_backtest(df, target, units=1, **params)
        np.testing.assert_allclose(fixed, [100, 101, 103, 105, 110])
        with self.assertRaises(ValueError):
            run_backtest(df, -target, invest_all=True, **params)


if __name__ == "__main__":
    unittest.main()

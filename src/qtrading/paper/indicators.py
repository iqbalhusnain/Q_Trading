"""Causal indicators for Strategy C paper engine.

All computations use only information available up to the provided bar index.
No future bars, no full-sample normalization/quantiles.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


ZWIN = 96
ER_WIN = 96
VOL_WIN = 63
PCTL_WINDOW = 2000
PCTL_MIN = 500
HOLD_BARS = 20


def zscore_at(close: np.ndarray, i: int, window: int = ZWIN) -> float:
    """Z-score at closed bar i using only close[i-window+1:i+1]."""
    if i < window - 1:
        return np.nan
    w = close[i - window + 1:i + 1]
    if np.any(~np.isfinite(w)):
        return np.nan
    m = w.mean()
    sd = w.std(ddof=1)
    if sd <= 0 or not np.isfinite(sd):
        return np.nan
    return float((close[i] - m) / sd)


def efficiency_ratio_at(close: np.ndarray, i: int, window: int = ER_WIN) -> float:
    if i < window:
        return np.nan
    seg = close[i - window:i + 1]
    if np.any(~np.isfinite(seg)):
        return np.nan
    net = abs(seg[-1] - seg[0])
    path = np.abs(np.diff(seg)).sum()
    if path <= 0:
        return np.nan
    return float(net / path)


def vol_at(close: np.ndarray, i: int, window: int = VOL_WIN) -> float:
    # matches mr_alpha: diff(close, prepend=close[0]) / close then rolling std(window)
    if i < window:
        return np.nan
    # need returns for i-window+1 .. i (window values) corresponding to rolling(window).std()
    rets = []
    for j in range(i - window + 1, i + 1):
        prev = close[j - 1] if j > 0 else close[0]
        denom = close[j]
        if not np.isfinite(prev) or not np.isfinite(denom) or denom == 0:
            return np.nan
        rets.append((close[j] - prev) / denom)
    r = np.asarray(rets, dtype=float)
    if len(r) < 2:
        return np.nan
    return float(r.std(ddof=1))


def causal_percentile_at(series: np.ndarray, i: int, window: int = PCTL_WINDOW, min_periods: int = PCTL_MIN) -> float:
    """Percentile rank of value at i inside its own past window (including i).

    Matches scripts/mr_alpha.causal_percentile() semantics:
    rolling(window, min_periods).apply(lambda x: (x[-1] > x[:-1]).mean())
    """
    if i < 0 or not np.isfinite(series[i]):
        return np.nan
    start = max(0, i - window + 1)
    w = series[start:i + 1]
    w = w[np.isfinite(w)]
    if len(w) < min_periods:
        return np.nan
    current = w[-1]
    past = w[:-1]
    if len(past) == 0:
        return np.nan
    return float((current > past).mean())


def tercile(v: float) -> float:
    if not np.isfinite(v):
        return np.nan
    # match regime_alpha.tercile: [0,1/3)=0, [1/3,2/3)=1, [2/3,1]=2
    if 0 <= v < 1 / 3:
        return 0
    if 1 / 3 <= v < 2 / 3:
        return 1
    if 2 / 3 <= v <= 1:
        return 2
    return np.nan


def cross_sign(z_prev: float, z_cur: float) -> int | None:
    if not (np.isfinite(z_prev) and np.isfinite(z_cur)):
        return None
    if z_prev > -2 >= z_cur:
        return -1
    if z_prev < 2 <= z_cur:
        return 1
    return None

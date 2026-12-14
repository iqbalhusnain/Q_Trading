"""Walk-forward turning-point SVR from El-Yaniv & Faynburd (arXiv:1209.0127).

The oscillator is a retrospective training label. Never compute it on the
whole series and split the resulting labels. Both segment boundaries matter.
"""
from itertools import product

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from sklearn.svm import SVR

# Section 9.5 specifies sigma. sklearn's RBF takes gamma = 1 / sigma**2.
GRID = tuple(product((0.1, 1, 100), (0.1, 1, 100), (0.01, 0.05, 0.1)))
THRESHOLDS = np.arange(101) / 100


def features(close, window=8, fourier=True):
    """Row t describes only close[t-window:t]. Flat windows map to zero."""
    x = np.asarray(close, dtype=float)
    if window < 2 or len(x) <= window:
        raise ValueError("need a window >= 2 and more closes than the window")
    past = sliding_window_view(x[:-1], window)
    span = np.ptp(past, axis=1, keepdims=True)
    z = (past - past.min(axis=1, keepdims=True)) / np.where(span > 0, span, 1)
    if fourier:
        spectrum = np.fft.rfft(z, axis=1)[:, 1:] / window  # omit DC
        amplitude = np.abs(spectrum)
        phase = np.where(amplitude > 1e-12, (np.angle(spectrum) + np.pi) / (2*np.pi), 0)
        z = np.column_stack((z, amplitude, phase))
    return np.pad(z, ((window, 0), (0, 0)), constant_values=np.nan)


def oscillator(close, pivot="degree", k=10, move=0.02, horizon=6):
    """Section 3 on one bounded segment. Leave unbracketed labels missing."""
    x = np.asarray(close, dtype=float)
    if pivot not in ("degree", "momentum", "impact"):
        raise ValueError("unknown pivot type")
    if k < 1 or horizon < 1 or not 0 < move < 1:
        raise ValueError("k and horizon must be positive and move in (0, 1)")
    y = np.full(len(x), np.nan)
    radius = k if pivot == "degree" else 1
    if len(x) < 2 * radius + 1:
        return y
    windows = sliding_window_view(x, 2 * radius + 1)
    middle = windows[:, radius]
    sides = np.delete(windows, radius, axis=1)
    peaks = middle > sides.max(axis=1)
    troughs = middle < sides.min(axis=1)

    pivots = []
    for j in np.flatnonzero(peaks | troughs):
        t, peak = j + radius, peaks[j]
        if pivot != "degree":
            # Positive excursions are favourable for both pivot types.
            direction = -1 if peak else 1
            future = x[t+1:]
            if pivot == "momentum":
                if len(future) < horizon:
                    continue
                future = future[:horizon]
            change = direction * (future - x[t])
            if pivot == "impact":
                broken = np.flatnonzero(change < 0)
                if len(broken):
                    change = change[:broken[0]]
            if change.max(initial=0) < move * x[t]:
                continue

        # Retain the strongest candidate in a run of like pivots.
        if pivots and pivots[-1][1] == peak:
            old = x[pivots[-1][0]]
            if (peak and x[t] <= old) or (not peak and x[t] >= old):
                continue
            pivots.pop()
        pivots.append((t, peak))

    for (a, peak), (b, _) in zip(pivots, pivots[1:]):
        lo, hi = (x[b], x[a]) if peak else (x[a], x[b])
        if hi > lo:
            y[a:b+1] = np.clip((x[a:b+1] - lo) / (hi - lo), 0, 1)
    return y


def best_thresholds(y, prediction):
    """Minimize unweighted TpRMSE (section 5.1) over ordered threshold pairs.

    A prediction beyond the *opposite* threshold can match two cases.
    Use the first matching case in the paper (high errors take precedence).
    """
    actual = np.asarray(y)[:, None]
    pred = np.asarray(prediction)[:, None]
    delta = pred - THRESHOLDS
    high_error = np.where(actual == 1, delta < 0, delta > 0)
    low_error = np.where(actual == 0, delta > 0, delta < 0)
    squared = delta**2
    # Rows are low thresholds and columns high thresholds.
    loss = (squared * high_error).sum(axis=0) + (squared * low_error).T @ (~high_error)
    loss[np.tril_indices(len(THRESHOLDS))] = np.inf
    i, j = np.unravel_index(loss.argmin(), loss.shape)
    return np.sqrt(loss[i, j] / len(y)), THRESHOLDS[i], THRESHOLDS[j]


def select_model(x_train, y_train, x_valid, y_valid, grid):
    """Fit on training rows only. Select the model and both cutoffs on validation."""
    best = None
    for cost, sigma, epsilon in grid:
        model = SVR(kernel="rbf", C=cost, gamma=1 / sigma**2, epsilon=epsilon)
        model.fit(x_train, y_train)
        score, low, high = best_thresholds(y_valid, model.predict(x_valid))
        if best is None or score < best[0]:
            best = score, model, dict(C=cost, sigma=sigma, epsilon=epsilon,
                                      low=low, high=high, validation_tp_rmse=score)
    return best[1], best[2]


def walk_forward(df, *, train=504, validation=60, test=60, window=8,
                 pivot="degree", k=10, move=0.02, horizon=6, fourier=True, grid=GRID):
    """Return close-time targets, predictions and a log of each unseen block.

    Each fold uses [train][validation][test] in chronological order. A new
    model inherits the position. Unusable folds explicitly target cash.
    """
    x = df["close"].to_numpy(dtype=float)
    if not np.isfinite(x).all() or (x <= 0).any():
        raise ValueError("closes must be finite and positive")
    first = train + validation
    if min(train, validation, test) < 1 or train <= window or not grid:
        raise ValueError("invalid segment lengths, window or grid")
    if len(x) < first + 2:
        raise ValueError(f"need at least {first + 2} bars for one out-of-sample fill")
    X = features(x, window, fourier)

    def segment(start, end):
        y = oscillator(x[start:end], pivot, k, move, horizon)
        rows = X[start:end]
        valid = np.isfinite(y) & np.isfinite(rows).all(axis=1)
        return rows[valid], y[valid]

    target = np.zeros(len(x))
    prediction = np.full(len(x), np.nan)
    folds = []
    state = 0
    for start in range(first, len(x), test):
        stop = min(start + test, len(x))
        split = start - validation
        xt, yt = segment(split - train, split)
        xv, yv = segment(split, start)
        row = dict(train_start=split-train, validation_start=split, test_start=start,
                   test_end=stop-1, train_labels=len(yt), validation_labels=len(yv))
        folds.append(row)
        # Require both extremes on each side of the train/validation split.
        if any(0 not in y or 1 not in y for y in (yt, yv)):
            row["status"] = "insufficient_pivots"
            state = 0
            continue
        model, params = select_model(xt, yt, xv, yv, grid)
        row.update(status="ok", **params)
        prediction[start:stop] = model.predict(X[start:stop])
        for i in range(start, stop):
            if prediction[i] < params["low"]:
                state = 1
            elif prediction[i] > params["high"]:
                state = 0
            target[i] = state
    signals = pd.DataFrame({"target": target, "prediction": prediction}, index=df.index)
    return signals, pd.DataFrame(folds)

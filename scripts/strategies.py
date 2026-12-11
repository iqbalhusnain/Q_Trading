"""Trading signal generators.

Every strategy takes a candle DataFrame (datetime/open/high/low/close/spread)
and returns a target-position Series aligned with it, using only information
available at each bar's close (the backtester executes changes on the next bar).
"""
import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view


def mean_reversion_zscore(df, window=96, entry=2.0, exit=0.5):
    """Chan-style mean reversion: bet against stretched prices.

    Short when the close is ``entry`` std above its rolling mean, long when
    ``entry`` std below, flatten once the z-score comes back inside ``exit``.
    Default window is 96 bars = one day on M15.
    """
    close = df["close"]
    z = (close - close.rolling(window).mean()) / close.rolling(window).std()

    pos = np.zeros(len(df))
    state = 0
    for i in range(len(df)):
        zi = z.iloc[i]
        if not np.isnan(zi):
            if state == 0:
                if zi > entry:
                    state = -1
                elif zi < -entry:
                    state = 1
            elif state == 1 and zi > -exit:
                state = 0
            elif state == -1 and zi < exit:
                state = 0
        pos[i] = state
    return pd.Series(pos, index=df.index, name="target")


def momentum_ma(df, fast=16, slow=64):
    """Trend following: long while the fast MA is above the slow MA, else short."""
    f = df["close"].rolling(fast).mean()
    s = df["close"].rolling(slow).mean()
    return np.sign(f - s).fillna(0).rename("target")


def turning_point_regime(df, k=12):
    """Market regime from confirmed swing highs/lows (Dow-style structure).

    Up regime (+1): the last two swing highs and the last two swing lows are
    both rising (higher highs + higher lows). Down regime (-1): both falling.
    Neutral (0) otherwise.

    A swing at bar t-k is only confirmed at bar t (it needs k bars on each
    side), so this uses no future information.
    """
    high, low = df["high"], df["low"]
    window = 2 * k + 1
    sh_confirmed = high.shift(k).eq(high.rolling(window).max())
    sl_confirmed = low.shift(k).eq(low.rolling(window).min())

    sh, sl = high.to_numpy(), low.to_numpy()
    shc, slc = sh_confirmed.to_numpy(), sl_confirmed.to_numpy()
    swings_h, swings_l = [], []  # confirmed swings, newest last
    regime = np.zeros(len(df))
    for i in range(len(df)):
        if shc[i]:
            swings_h = (swings_h + [sh[i - k]])[-2:]
        if slc[i]:
            swings_l = (swings_l + [sl[i - k]])[-2:]
        if len(swings_h) == 2 and len(swings_l) == 2:
            if swings_h[1] > swings_h[0] and swings_l[1] > swings_l[0]:
                regime[i] = 1
            elif swings_h[1] < swings_h[0] and swings_l[1] < swings_l[0]:
                regime[i] = -1
    return pd.Series(regime, index=df.index, name="regime")


def momentum_regime(df, fast=16, slow=64, k=12):
    """Momentum, but only in the direction of the turning-point regime."""
    base = momentum_ma(df, fast=fast, slow=slow)
    regime = turning_point_regime(df, k=k)
    pos = np.where((regime == 1) & (base > 0), 1,
                   np.where((regime == -1) & (base < 0), -1, 0))
    return pd.Series(pos, index=df.index, name="target")


def meanrev_regime(df, window=96, entry=2.0, exit=0.5, k=12):
    """Mean reversion, but only while the turning-point regime is neutral (ranging)."""
    base = mean_reversion_zscore(df, window=window, entry=entry, exit=exit)
    regime = turning_point_regime(df, k=k)
    return base.where(regime == 0, 0).rename("target")


# ---------------------------------------------------------------------------
# Turning-point oscillator (El-Yaniv & Faynburd, arXiv:1209.0127)
# ---------------------------------------------------------------------------

def _tp_pivots(close, k):
    """Confirmed pivots of degree k: (times, values, types), type 1=peak, 0=trough.

    A bar is a pivot of degree k when it is the extreme of the k bars on each
    side, so it is only confirmed k bars later. Consecutive pivots are forced
    to alternate; on a repeated type the more extreme pivot is kept.
    """
    s = pd.Series(close)
    win = 2 * k + 1
    is_peak = s.shift(k).eq(s.rolling(win, min_periods=win).max()).to_numpy()
    is_trough = s.shift(k).eq(s.rolling(win, min_periods=win).min()).to_numpy()
    times, values, types = [], [], []
    for i in range(len(close)):
        if is_peak[i] == is_trough[i]:  # neither, or a flat window: skip
            continue
        typ, t = (1, i - k) if is_peak[i] else (0, i - k)
        v = close[t]
        if types and types[-1] == typ:
            if (typ == 1 and v > values[-1]) or (typ == 0 and v < values[-1]):
                times[-1], values[-1] = t, v
        else:
            times.append(t)
            values.append(v)
            types.append(typ)
    return np.asarray(times), np.asarray(values), np.asarray(types)


def _oscillator_from_pivots(close, times, values, types):
    """TP oscillator in [0, 1]: 0 at troughs, 1 at peaks, interpolated between."""
    n = len(close)
    gamma = np.full(n, 0.5)
    if len(times) < 2:
        return gamma
    pos = np.searchsorted(times, np.arange(n), side="right") - 1
    inside = (pos >= 0) & (pos + 1 < len(times))
    p = np.clip(pos, 0, len(times) - 1)
    q = np.clip(pos + 1, 0, len(times) - 1)
    trough = np.where(types[p] == 0, values[p], values[q])
    peak = np.where(types[p] == 0, values[q], values[p])
    denom = peak - trough
    ok = inside & (denom > 0)
    gamma[ok] = np.clip((close[ok] - trough[ok]) / denom[ok], 0.0, 1.0)
    gamma[times[types == 0]] = 0.0
    gamma[times[types == 1]] = 1.0
    return gamma


def tp_oscillator(df, k=10):
    """Turning-point oscillator in [0, 1] of confirmed degree-k pivots."""
    close = df["close"].to_numpy(dtype=float)
    return pd.Series(_oscillator_from_pivots(close, *_tp_pivots(close, k)),
                     index=df.index, name="tp_osc")


def _tp_features(close, window):
    """Backward-window prices normalized by the last price + Fourier amplitude/phase."""
    win = sliding_window_view(close, window)     # row i covers close[i..i+window-1]
    norm = win / win[:, -1:]                     # scale-free, last price = 1
    spec = np.fft.rfft(norm, axis=1)
    half = spec[:, 1:(window + 1) // 2]           # skip the DC component
    feats = np.hstack([norm, np.abs(half), np.angle(half)])
    return np.vstack([np.repeat(feats[:1], window - 1, axis=0), feats])


def tp_oscillator_strategy(df, window=8, k=10, entry=0.2, exit=0.8, refit=128,
                           train_cap=2000, ridge=1e-3):
    """Trade the predicted extremes of the TP oscillator.

    Feature vector: normalized prices of the backward window plus Fourier
    amplitude/phase coefficients (as in the paper). A ridge regression is
    refit every ``refit`` bars on the history that is *fully determined* by
    then - a pivot, and hence the oscillator label, is only final once the
    next opposite pivot is confirmed - and predicts the oscillator bar by
    bar. Long when the prediction drops below ``entry`` (approaching a
    trough), short when it rises above ``exit`` (approaching a peak), and
    hold the position in between.
    """
    close = df["close"].to_numpy(dtype=float)
    n = len(close)
    times, values, types = _tp_pivots(close, k)
    # a pivot can still be revised until the next (opposite) pivot is confirmed
    final = np.append(times[1:] + k, np.inf)

    X = np.hstack([_tp_features(close, window), np.ones((n, 1))])
    d = X.shape[1]
    pred = np.full(n, 0.5)
    for start in range(window + k, n, refit):
        end = min(start + refit, n)
        m = int(np.searchsorted(final, start, side="right"))  # finalized pivots
        if m < 2:
            continue
        prefix = _oscillator_from_pivots(close, times[:m], values[:m], types[:m])
        avail = min(start, int(times[m - 1]) + 1)  # labels before this are fixed
        lo = max(window - 1, avail - train_cap)
        if avail - lo < 20:
            continue
        Xtr, ytr = X[lo:avail], prefix[lo:avail]
        A = Xtr.T @ Xtr + ridge * np.eye(d)
        w = np.linalg.solve(A, Xtr.T @ ytr)
        pred[start:end] = X[start:end] @ w

    state = np.zeros(n)
    cur = 0.0
    for i in range(n):
        if pred[i] < entry:
            cur = 1.0
        elif pred[i] > exit:
            cur = -1.0
        state[i] = cur
    return pd.Series(state, index=df.index, name="target")


"""Trading signal generators.

Every strategy takes a candle DataFrame (datetime/open/high/low/close/spread)
and returns a target-position Series aligned with it, using only information
available at each bar's close (the backtester executes changes on the next bar).
"""
import numpy as np
import pandas as pd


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

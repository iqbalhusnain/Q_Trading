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

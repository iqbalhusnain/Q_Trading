"""Minimal bar-by-bar backtester for MT5 candle data.

A strategy produces a *target position* for every bar, decided from information
available at that bar's close. The engine executes position changes at the NEXT
bar's open, crossing the bid/ask spread, and tracks the equity curve.

Conventions:
  * OHLC prices are bid prices (MT5 export). Buying pays ``open + spread``,
    selling receives ``open``, so one round trip costs exactly one spread.
  * P&L is expressed in the quote currency of the instrument (no FX conversion).
  * No leverage, borrowing costs or slippage beyond the spread are modelled.
"""
import matplotlib
matplotlib.use("Agg")  # headless: only save figures, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

BARS_PER_YEAR = {"M15": 96 * 252, "H1": 24 * 252, "H4": 6 * 252, "D1": 252}  # 252 trading days
RESAMPLE_RULES = {"H1": "1h", "H4": "4h", "D1": "1d"}  # M15 -> higher timeframe fallback

STAT_LABELS = {
    "final_equity": "Final equity",
    "net_pnl": "Net P&L",
    "return_pct": "Return %",
    "buy_hold_pnl": "Buy & hold P&L",
    "cagr_pct": "CAGR %",
    "sharpe": "Sharpe (daily)",
    "max_drawdown_pct": "Max drawdown %",
    "trades": "Trades",
    "costs": "Spread costs",
    "in_market_pct": "Time in market %",
    "blown_up": "Account blown",
}


def run_backtest(df, target, units=100000.0, point=1e-5, initial_equity=10000.0,
                 spread_mult=1.0, fx=None, bars_per_year=BARS_PER_YEAR["M15"],
                 invest_all=False):
    """Run a backtest.

    df: candle DataFrame with datetime/open/high/low/close/spread columns.
    target: desired position per bar (e.g. -1, 0, +1), decided at that bar's close.
    units: position size when target is 1 (100000 = 1 standard lot of the base currency).
    point: price value of one spread point for this symbol.
    spread_mult: stress-test factor applied to the recorded spread.
    invest_all: binary long/cash targets. Spend available cash at the next
        ask and keep those units until exit. Overrides fixed units.

    Returns (equity Series, stats dict).
    """
    if "datetime" in df.columns:
        df = df.set_index("datetime")
    if isinstance(target.index, pd.DatetimeIndex):
        target = target.reindex(df.index)
    else:
        if len(target) != len(df):
            raise ValueError("target must be aligned with df by datetime index or by position")
        target = pd.Series(target.to_numpy(dtype=float), index=df.index)
    target = target.fillna(0.0)

    o = df["open"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    n = len(df)
    fx_arr = fx.reindex(df.index).to_numpy(dtype=float) if fx is not None else np.ones(n)
    s = df["spread"].to_numpy(dtype=float) * point * spread_mult * fx_arr
    if invest_all and not target.isin([0, 1]).all():
        raise ValueError("invest_all requires binary long/cash targets")
    desired_all = target.to_numpy(dtype=float) * (1 if invest_all else units)

    equity = np.empty(n)
    cash = initial_equity
    pos = 0.0
    trades = 0
    costs = 0.0
    bars_in_market = 0
    blown = False

    for i in range(n):
        if i > 0:
            desired = desired_all[i - 1]  # signal from the previous close
            if invest_all and desired:
                desired = pos if pos else cash / (o[i] + s[i])
            if desired != pos:
                trade = desired - pos
                price = o[i] + s[i] if trade > 0 else o[i]
                cash -= trade * price
                costs += (max(trade, 0) if invest_all else abs(trade)) * s[i]
                pos = desired
                trades += 1
        if pos != 0:
            bars_in_market += 1
        equity[i] = cash + pos * c[i]
        if not blown and equity[i] <= 0:
            # Margin call: the account is wiped out, trading stops.
            blown = True
            desired_all[i:] = 0.0
            cash = 0.0
            pos = 0.0
            equity[i] = 0.0

    eq = pd.Series(equity, index=df.index, name="equity")
    stats = performance_stats(eq, df["close"], initial_equity, trades, costs, bars_in_market,
                              units, blown, bars_per_year)
    if invest_all:
        # Match the earliest possible fill and mark the final holding at bid.
        stats["buy_hold_pnl"] = initial_equity * (c[-1] / (o[1] + s[1]) - 1) if n > 1 else 0
    return eq, stats


def resample_candles(df, rule):
    """Aggregate M15 candles into a larger timeframe (rule like "1h" or "4h").

    Spread becomes the mean spread over the aggregated bars (a cost estimate).
    Empty bins (weekends, holidays) are dropped.
    """
    agg = df.set_index("datetime").resample(rule, label="left", closed="left").agg({
        "open": "first", "high": "max", "low": "min", "close": "last",
        "volume": "sum", "spread": "mean", "real_volume": "sum",
    })
    return agg.dropna(subset=["open"]).reset_index()


def performance_stats(equity, close, initial_equity, trades, costs, bars_in_market, units,
                      blown=False, bars_per_year=BARS_PER_YEAR["M15"], trading_days=252):
    daily = equity.resample("1D").last().dropna()
    dret = daily.pct_change().dropna()
    sharpe = (float(dret.mean() / dret.std() * np.sqrt(trading_days))
              if len(dret) > 2 and dret.std() > 0 else float("nan"))
    max_dd = float((equity / equity.cummax() - 1).min())
    years = len(equity) / bars_per_year
    final = float(equity.iloc[-1])
    cagr = (final / initial_equity) ** (1 / years) - 1 if years > 0 and final > 0 else float("nan")
    return {
        "final_equity": final,
        "net_pnl": final - initial_equity,
        "return_pct": (final / initial_equity - 1) * 100,
        "buy_hold_pnl": float(close.iloc[-1] - close.iloc[0]) * units,
        "cagr_pct": cagr * 100,
        "sharpe": sharpe,
        "max_drawdown_pct": max_dd * 100,
        "trades": trades,
        "costs": costs,
        "in_market_pct": bars_in_market / len(equity) * 100,
        "blown_up": blown,
    }


def format_stats(stats):
    lines = []
    for key, value in stats.items():
        label = STAT_LABELS.get(key, key)
        if key == "trades":
            lines.append(f"{label:<18} {int(value):>12,}")
        elif key == "blown_up":
            lines.append(f"{label:<18} {('yes' if value else 'no'):>12}")
        elif key in ("sharpe",):
            lines.append(f"{label:<18} {value:>12.2f}")
        elif key.endswith("_pct"):
            lines.append(f"{label:<18} {value:>11.2f}%")
        else:
            lines.append(f"{label:<18} {value:>12,.2f}")
    return "\n".join(lines)


def plot_equity(equity, title, path):
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 7), sharex=True,
                                  gridspec_kw={"height_ratios": [3, 1]})
    ax1.plot(equity.index, equity.to_numpy(), linewidth=0.8)
    ax1.set_title(title)
    ax1.set_ylabel("equity")
    ax1.grid(alpha=0.3)
    drawdown = equity / equity.cummax() - 1
    ax2.fill_between(equity.index, drawdown.to_numpy(), 0, color="tab:red", alpha=0.4)
    ax2.set_ylabel("drawdown")
    ax2.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)

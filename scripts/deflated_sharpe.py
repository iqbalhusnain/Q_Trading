"""Deflated Sharpe Ratio (Bailey & Lopez de Prado) for each symbol's best grid combo.

The best Sharpe out of a grid is inflated by selection: with N trials, the expected
maximum Sharpe under "no skill at all" is already above 0. The DSR discounts the
winner by that expectation and by the non-normality of its returns, giving the
probability that the selected strategy's true Sharpe is above 0 *after* the search.

Usage:
    python scripts/deflated_sharpe.py --strategy momentum --timeframe D1
    python scripts/deflated_sharpe.py --strategy momentum_regime --timeframe H1
    python scripts/deflated_sharpe.py --strategy momentum --timeframe H4 --symbols EURUSD XAUUSD
"""
import argparse
import math
from statistics import NormalDist
from types import SimpleNamespace

import pandas as pd

from backtest import BARS_PER_YEAR, run_backtest
from run_backtest import POINTS, STRATEGIES, lot_units, prepare_candles
from sweep import RESULTS_DIR

EULER = 0.5772156649015329
ND = NormalDist()  # standard normal: ND.cdf, ND.inv_cdf
TRADING_DAYS = 252


def expected_max_sharpe(trial_sharpes):
    """E[max Sharpe] under the null of zero skill across N trials."""
    srs = trial_sharpes.dropna()
    n = len(srs)
    if n <= 1:
        return 0.0
    var = srs.var(ddof=1)
    if not var > 0:
        return 0.0
    return math.sqrt(var) * ((1 - EULER) * ND.inv_cdf(1 - 1 / n)
                             + EULER * ND.inv_cdf(1 - 1 / (n * math.e)))


def deflated_sharpe(sr, sr_trials, n_obs, skew, kurt):
    """P(true Sharpe > 0) after deflating for the number of trials.

    sr: best per-observation Sharpe, sr_trials: all trial Sharpes (same frequency),
    n_obs: number of return observations, skew/kurt: moments of the winner's
    returns (kurt: non-excess).
    """
    sr0 = expected_max_sharpe(sr_trials)
    denom = math.sqrt((1 - skew * sr + (kurt - 1) / 4 * sr ** 2) / (n_obs - 1))
    return ND.cdf((sr - sr0) / denom)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strategy", required=True,
                        choices=["meanrev", "momentum", "meanrev_regime", "momentum_regime",
                                 "tp_oscillator"])
    parser.add_argument("--timeframe", required=True, choices=sorted(BARS_PER_YEAR))
    parser.add_argument("--symbols", nargs="+", help="subset (default: all in the sweep CSV)")
    parser.add_argument("--min-days", type=int, default=60,
                        help="skip selections with fewer daily returns than this")
    args = parser.parse_args()

    results = pd.read_csv(RESULTS_DIR / f"sweep_{args.strategy}_{args.timeframe}.csv")
    if args.symbols:
        results = results[results["symbol"].isin(args.symbols)]
    param_cols = [c for c in ("fast", "slow", "k", "window", "entry", "exit")
                  if c in results.columns]

    rows = []
    for symbol, sub in results.groupby("symbol"):
        valid = sub[~sub["blown_up"]].dropna(subset=["sharpe"])
        if valid.empty:
            continue
        best = valid.loc[valid["sharpe"].idxmax()]

        # Re-run the winner to recover its daily return series.
        df, fx = prepare_candles(symbol, args.timeframe)
        params = SimpleNamespace(**{c: best[c] for c in param_cols})
        eq, _ = run_backtest(df, STRATEGIES[args.strategy](df, params),
                             units=lot_units(symbol), point=POINTS[symbol], fx=fx,
                             bars_per_year=BARS_PER_YEAR[args.timeframe])
        daily = eq.resample("1D").last().dropna().pct_change(fill_method=None).dropna()
        if len(daily) < args.min_days or daily.std() == 0:
            continue
        sr = daily.mean() / daily.std()  # per-day Sharpe
        # Every combination was a trial. Blown accounts are evidence against skill,
        # so they count with the worst observed Sharpe instead of being dropped.
        trial_sr = sub["sharpe"].copy()
        floor = sub.loc[~sub["blown_up"], "sharpe"].min()
        trial_sr[sub["blown_up"]] = floor if pd.notna(floor) else -1.0
        trials = trial_sr.dropna() / math.sqrt(TRADING_DAYS)  # annualized -> per-day
        dsr = deflated_sharpe(sr, trials, len(daily), daily.skew(), daily.kurt() + 3)
        rows.append({
            "symbol": symbol,
            "combo": "/".join(f"{params.__dict__[c]:g}" for c in param_cols),
            "sharpe_ann": sr * math.sqrt(TRADING_DAYS),
            "trials": int(trials.notna().sum()),
            "dsr": dsr,
        })

    out = pd.DataFrame(rows).sort_values("dsr", ascending=False)
    print(f"{args.strategy} {args.timeframe}: DSR per symbol selection "
          f"(>= 0.95 = significant after the search)")
    print(out.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print(f"\nDSR >= 0.95: {(out['dsr'] >= 0.95).sum()} of {len(out)} symbols"
          f"  | median DSR {out['dsr'].median():.3f}")


if __name__ == "__main__":
    main()

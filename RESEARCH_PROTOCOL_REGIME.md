# Research protocol - regime-dependent mean reversion vs momentum

Frozen 2026-12-15, **before** running any regime experiment. Any later change is
recorded as a deviation in RESEARCH_REGIME_ALPHA.md, not silently applied.

## Hypotheses (unproven)

- H1: extreme price deviations tend to reverse.
- H2: extreme price deviations tend to continue.
- H3: the dominant behavior depends on market regime.
- H4: strong trends plus extreme deviations produce exhaustion and reversal.
- H5: high volatility strengthens reversal.
- H6: some instruments are persistently momentum-like, others mean-reverting.
- H7: a causal regime-switching strategy beats unconditional mean reversion and
  unconditional momentum after costs.

## Data and parameters (fixed for the primary experiment)

- Exness MT5 D1, all 28 instruments, full local history, raw quote prices.
- Deviation: z-score of close, window 96.
- Regime indicators: Kaufman efficiency ratio (window 96), realized volatility
  (63 bars), ATR/price (14 bars), confirmed turning-point regime (k = 12),
  MA slope sign (96 bars).
- Percentiles: trailing window 2,000 bars, minimum 500 bars - causal.
- Regime buckets: terciles of the causal percentile (low < 1/3, medium, high > 2/3).
- Primary deviation threshold: |z| = 2 at a crossing event.
- Primary horizon: 20 bars (1, 3, 5, 10, 15, 20, 30, 40 reported).
- Execution: signal at close t, entry at open t+1.
- Costs: 1x recorded spread (1.5x and 2x as sensitivity).

## Events

A signal event is a *crossing* of |z| through 2 (from inside to outside), one per
extreme movement. Repeated bars inside the same extreme are counted for IC
analysis but not as independent events. The number of independent events is
reported next to the number of observations everywhere.

## Regime matrix

3x3: trend-strength tercile (efficiency ratio) x volatility tercile. Also:
deviation aligned with (sign z = sign slope) vs opposed to the trend, and the
TP regime state (-1/0/+1).

## Statistical tests

- Per-instrument: HAC (Newey-West, maxlags = horizon) t-test of the forward
  return on z.
- Aggregate: Fisher combination of per-instrument HAC p-values, BH-adjusted.
- Confidence intervals: synchronized calendar-time block bootstrap
  (block 250 bars; sensitivity 125/500).
- Within-regime cells: bootstrap over instruments for the mean IC and mean
  event return; BH over cells per horizon.
- Multiple-testing families are declared per table in the results.

## Acceptance criteria for a tradable edge

A regime condition is "promising" only if all hold:
1. mean net event return > 0 after 1x spread with a 95 % CI excluding 0;
2. at least 200 independent events and 15 instruments;
3. the sign is consistent in at least 3 of 4 chronological quarters;
4. it survives 1.5x spread;
5. the effect is not driven by one instrument (leave-one-out CI still > 0).

A strategy is "robust" only if it passes criteria 1-5 in walk-forward with
purged labels, and its Deflated Sharpe remains plausible given the number of
variants tried.

## Explicitly exploratory (not confirmatory)

- Any exit rule other than the fixed 20-bar hold.
- Any horizon other than 20.
- The 3x3 matrix cells beyond their predeclared primary reading (IC sign).
- All previous mean-reversion results (already examined data).

## Stop rules

No parameter is changed after seeing results to chase profitability. If no
regime cell passes the acceptance criteria, the conclusion is reported as
negative. The number of variants evaluated is tracked in the report.

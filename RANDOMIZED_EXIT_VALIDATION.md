# Randomized-exit validation

Source: `results/abc_correctness_v5/placebo_*.csv`, `holding_duration_comparison.csv`.
Actual B distribution over 439 opportunities: 163 early exits (duration = repeat
execution bar - entry bar), 276 full 20-bar holds; mean +0.550 %, ES95 -6.45 %.

## Legacy benchmark (invalid, withdrawn)

Selected only positions known to trigger and exited them before their actual repeat.
It embedded future repeat status and dates. Result: B at the 0th percentile. Retained
only as a labelled regression fixture.

## Corrected global permutation (10,000 randomizations)

| Metric | Actual B | Placebo mean | Placebo SD | 2.5 % | 97.5 % | Actual pct. | p one-sided |
|---|---|---|---|---|---|---|---|
| Mean % | +0.550 | +0.301 | 0.100 | +0.101 | +0.451 | 99.87 | 0.001 |
| ES95 % | -6.45 | -10.31 | 1.00 | -11.9 | -8.15 | 100.0 | 0.0006 |

The actual repeat-based exit lies in the best ~0.1 % of random assignments of the same
holding-duration multiset - i.e. the repeated crossing carries genuine timing
information relative to random exits.

## Stratified permutation (within instrument, 10,000 randomizations)

Same conclusion: mean percentile 99.8, ES95 percentile 100. Groups with a single
opportunity cannot be randomized; their durations stay fixed and are documented in the
summary.

## Causal benchmark (expanding history only)

Eligible sample 387 (52 warm-up opportunities excluded because fewer than 50 prior
resolved opportunities existed); historical early-exit probability 30.5 %.

| Metric | Actual B | Causal placebo |
|---|---|---|
| Mean % | +0.501 | +0.221 |
| ES95 % | -6.60 | -12.01 |

A causal random-exit policy with the same historical exit propensity has both lower
mean and a much worse tail: most of its positions stay invested through the extreme
losses.

## Interpretation

- The corrected benchmarks reverse the legacy sign but do **not** establish B as a
  strategy: the primary test B vs A (hold) remains insignificant
  (+0.187 pp, 95 % CI -0.057..+0.473), because random exits are themselves worse than
  holding. Beating random exits is necessary but not sufficient.
- The full-sample duration distribution is known retrospectively; the global and
  stratified benchmarks are diagnostics, not deployable strategies. Only the causal
  benchmark is decision-time feasible.
- Exchangeability limitations: durations are not exchangeable across regimes or
  instruments, which is why the stratified variant is reported.

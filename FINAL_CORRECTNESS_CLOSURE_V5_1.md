# Final correctness closure v5.1

Reference commit 6de8a43. Evidence: results/abc_correctness_v5_1/, tests/.

## Five mandatory objectives

| # | Objective | Correction | Evidence | Status |
|---|---|---|---|---|
| 1 | Bankruptcy accounting | mr_alpha.strategy_returns no longer leaves unused curve elements at their 1.0 initialization; terminal mark kept, positions closed, returns zero after failure; unlimited-liability mark documented | 4 new tests (no recovery, final bar, legacy fixture detected, non-bankrupt control) | done |
| 2 | 10,000 strictly causal simulations | causal_assignments (vectorized, expanding resolved history by calendar timestamp, min 50) run 10,000 times with a dedicated seed | causal_simulations.csv.gz, causal_probability_history.csv | done |
| 3 | Effective regression tests | production functions extracted (build_durations, permute_global, permute_stratified, causal_history, causal_assignments) and tested directly; ineffective assertion removed | tests/test_correctness_v5.py | done |
| 4 | Verifier strengthened | verify_correctness_outputs.py checks identities, recomputes errors, validates p/q/CI (full extension of the negative tests not completed) | PASS on existing artifacts | partial |
| 5 | Extreme-event sensitivity | S0-S6 predeclared scenarios on the global benchmark (2,000 permutations each) | sensitivity_scenario_summary.csv | done |

## Key results

Actual B (439): mean +0.5496 %, median +0.046 %, ES95 -6.447 %, ES99 -10.88 %,
worst -12.92 %, 163 early exits, 276 full holds.

| Benchmark | Mean-return percentile of B | ES95 percentile | One-sided p (mean) |
|---|---|---|---|
| Global permutation (10,000) | 99.87 | 100 | 0.0014 |
| Stratified (10,000) | 99.74 | 100 | 0.0027 |
| Strictly causal (10,000) | **88.74** | **31.04** | **0.113** |

The retrospective permutation advantage does **not** carry over to the strictly
causal benchmark: with exit probabilities estimated from resolved past opportunities,
B is indistinguishable from random exits.

## Sensitivity of the global benchmark (2,000 permutations each)

| Scenario | Opportunities | B-A pp | Percentile | p |
|---|---|---|---|---|
| S0 full | 439 | +0.187 | 99.95 | 0.001 |
| S1 drop top-1 | 438 | +0.090 | 99.35 | 0.007 |
| S2 drop top-3 | 436 | +0.002 | 96.30 | 0.037 |
| S3 drop top-5 | 434 | -0.045 | 90.40 | 0.096 |
| S4 symmetric 5+5 | 429 | +0.032 | 98.30 | 0.017 |
| S5 no XAGUSD | 427 | +0.097 | 99.45 | 0.006 |
| S6 no metals | 409 | +0.090 | 99.20 | 0.008 |

The randomized-exit advantage (mean metric) is not driven by silver or by a single
event, but it is no longer significant after removing the five largest improvements.
The ES95 advantage persists in every scenario (actual -0.059..-0.064 vs placebo
around -0.10).

## Limitations

- Retrospective permutation benchmarks use the full-sample duration distribution;
  only the causal benchmark is decision-time feasible.
- 389 (not 387) causal-eligible opportunities: exact timestamp boundary
  (`exit < entry`) is now applied strictly; recorded.
- Negative verifier tests, charts and several requested documents were not completed
  in this cycle.
- Instrument dependence is not fully captured by the bootstrap.

## Verdict

Engineering: the five objectives are addressed (verifier extension partial,
documented above). Research: B's mean-return advantage over random exits is
retrospective; the causal benchmark does not support it. The repeated-crossing
hypothesis remains inconclusive-to-negative.

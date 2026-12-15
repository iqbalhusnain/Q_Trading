# Statistical correctness report

Source: `results/abc_correctness_v5/statistical_*.csv`. Cluster bootstrap over
instruments, 10,000 replications, seed 5. Primary comparison B-A (event-weighted);
equal-instrument weighting is secondary; C-A and C-B are secondary.

| Comparison | Weighting | Observed (pp) | Bootstrap bias | SE | 95 % CI | p (2-sided) | q (BH) |
|---|---|---|---|---|---|---|---|
| B-A | event | +0.186694 | -0.0005 | 0.137 | -0.057 .. +0.473 | 0.171 | 0.385 |
| B-A | equal instrument | +0.149690 | +0.0010 | 0.156 | -0.120 .. +0.488 | 0.332 | 0.385 |
| C-A | event | +0.354121 | -0.0010 | 0.271 | -0.129 .. +0.921 | 0.189 | 0.385 |
| C-A | equal instrument | +0.280200 | +0.0018 | 0.307 | -0.254 .. +0.946 | 0.355 | 0.385 |
| C-B | event | +0.167427 | -0.0005 | 0.134 | -0.072 .. +0.448 | 0.209 | 0.385 |
| C-B | equal instrument | +0.130500 | +0.0009 | 0.151 | -0.133 .. +0.459 | 0.385 | 0.385 |

- Point estimates come from the observed data; the bootstrap supplies bias, SE and CI
  only (the previous report quoted the bootstrap mean).
- p-values are null-centered bootstrap tests with finite-simulation correction
  (p never 0); BH over the six declared comparisons.
- None of the comparisons is significant; the minimum detectable effect at 80 % power
  for B-A is roughly 0.39 pp (SE 0.137), larger than the observed +0.19 pp.
- Limitations: instrument-cluster inference cannot capture all cross-instrument
  dependence (synchronized calendar-time inference is Assignment 3); 439 overlapping
  20-bar windows are not 439 independent observations; equal weights and event
  weights answer different questions and both are reported.
- Economic vs statistical significance: even the point estimate (+0.19 pp per trade)
  is an order of magnitude below the per-trade spread cost (~0.04-0.05 %) once
  multiplied by realistic trade counts, and it is not statistically distinguishable
  from zero.

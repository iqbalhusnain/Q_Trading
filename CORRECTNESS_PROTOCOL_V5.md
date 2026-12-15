# Correctness protocol v5

Frozen before regenerating results (reference commit 236b378).

Scope: correctness of the A/B/C matched-opportunity experiment only. No new
strategies, portfolios, walk-forward, PSR/DSR or parameter changes.

Planned corrections, each verified first:
1. Randomized-exit benchmark: the legacy version selected exit durations only
   for positions known to trigger, using their future repeat date. Replace with
   (a) global permutation of the complete holding-duration vector, (b) stratified
   permutation within instruments, (c) an expanding-history causal benchmark
   (minimum 50 resolved prior opportunities; only opportunities resolved before
   the current entry). 10,000 randomizations, fixed seeds, finite-simulation
   corrected p-values.
2. Extreme-event verification: the legacy audit assumed long positions and
   ignored momentum-leg costs. Replace with an independent reference engine
   (raw OHLC, spread at the execution bar, direction from the sign of z).
3. Statistics: point estimates from the observed data (not the bootstrap mean),
   cluster-bootstrap bias/SE/CIs, null-centered tests, BH over the six declared
   comparisons (3 comparisons x 2 weightings; equal-instrument is secondary).
4. Concentration and decomposition identities verified from full precision.

Acceptance criteria:
- every strategy return of all 439 opportunities reconciles with the independent
  engine to <= 1e-6 percentage points;
- the three named extreme observations match the independent engine;
- point estimates are seed- and replication-independent;
- 95 % CIs ordered, p in (0, 1], q >= p;
- permutation benchmarks preserve the duration multiset and exit counts;
- the verification command exits 0.

Known limitation: instrument-cluster inference cannot capture all dependence
between correlated FX instruments; synchronized calendar-time inference is
deferred to Assignment 3 as instructed.

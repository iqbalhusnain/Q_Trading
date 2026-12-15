# Bug fix report v5 - ABC correctness audit (2026-12-15)

All defects were independently verified before correction. Regression tests:
`tests/test_correctness_v5.py` (22 passed); full suite: 59 passed.

## 1. Randomized-exit look-ahead bias
- Original: `repeat_positions = df[df["triggered"]]`; exit durations were drawn
  only for positions known to trigger, before their actual repeat, with
  `hold = days_to_repeat - 1`.
- Problem: the placebo knew which positions would repeat, which never would,
  and when - invalid inference.
- Corrected: the complete duration vector (163 actual early-exit durations +
  276 full 20-bar holds) is permuted across all 439 opportunities,
  independently of each recipient's future. Stratified (within instrument) and
  expanding-history causal variants added.
- Test: multiset preservation, recipient independence, seed determinism.
- Impact: the legacy conclusion ("B is worse than random exits", 0th
  percentile) is **withdrawn**. The corrected benchmark puts B at the ~99.9th
  percentile of the placebo mean (see RANDOMIZED_EXIT_VALIDATION.md).

## 2. Extreme-event verification engine
- Original: the recomputation assumed long positions and ignored the
  momentum-leg cost, producing +44.50 % next to a production -44.54 %.
- Corrected: independent reference engine, direction from sign(z), entry ask /
  exit bid for longs, entry bid / exit ask for shorts, compounded flip.
- Test: long/short/flip/flat synthetic cases with unequal spreads.
- Impact: all three named events reconcile exactly; the earlier "sign
  contradiction" was an artifact of the audit routine, not the data.

## 3. Bootstrap mean reported as the point estimate
- Original: `ci()` returned `stats.mean()` as the estimate.
- Corrected: the estimate is computed from the observed data; the bootstrap
  provides bias, SE and CI only. Null-centered p-values replace the uncentered
  crossing fraction.
- Test: estimates are seed- and replication-independent.
- Impact: B-A event +0.186694 (was +0.1876 reported from bootstrap refinement),
  equal-instrument +0.149690, C-A +0.354121, C-B +0.167427 - matching the
  independent review exactly.

## 4. Decomposition identity label
- Original: `C - B` was labelled the momentum-leg gain; by compounding it is
  `momentum * (1 + B)`, not the momentum leg itself.
- Corrected: momentum leg reported separately; the exact identity
  `C = (1 + B)(1 + m) - 1` is asserted (max error 1.8e-15).
- Impact: the flip-gain-vs-B figures in earlier summaries were confounded by B;
  the standalone momentum leg table in `decomposition_corrected.csv` supersedes
  them.

## Checked and not reproduced
The XAGUSD 3680 timestamp (2026-01-01) is unusual for a D1 bar. Internal checks
(ordering, duplicates, OHLC consistency, spread units) pass; independent market
data verification is unavailable, so it is recorded as "internally reconciled;
independent market-price verification unavailable" - not classified as a data
error.

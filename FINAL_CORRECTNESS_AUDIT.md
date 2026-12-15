# Final correctness audit (v5)

## Verdict: PASS - correctness requirements satisfied for Assignment 1

All mandatory acceptance items are either completed with evidence in
`results/abc_correctness_v5/` or documented as out of scope for this assignment
(portfolio, walk-forward, PSR/DSR, calendar-time inference, charts - reserved for
Assignments 2-3 by the brief).

## Evidence

- Repository verified (remote, branch main, HEAD 236b378, clean tree).
- Baseline tests: 37 passed. Final suite: 59 passed (37 existing + 22 new).
- Legacy placebo bias demonstrated; corrected global, stratified and causal
  benchmarks executed with 10,000 simulations each.
- Extreme events: direction-corrected; all three reconcile exactly with the
  independent engine; the 2026-01-01 timestamp is flagged but not classified as an
  error without external evidence.
- Statistics: observed point estimates, matching cluster-bootstrap CIs, null-centered
  tests, BH. Nothing significant; minimum detectable effect 0.39 pp.
- Concentration: top-3 observations = 98.79 % of B-A.
- `python scripts/verify_correctness_outputs.py` -> PASS.

## Historical conclusions that must be revised

1. "Strategy B is worse than random exits" (0th percentile) - **withdrawn**; the
   corrected benchmark puts B at ~99.9th percentile of the placebo mean. B beats
   random exits, but not holding significantly.
2. "The extreme-event audit found a sign contradiction in XAGUSD" - **withdrawn**;
   it was an audit-routine error.
3. "B-A = +0.1876 from the bootstrap" - **revised** to the observed +0.186694.
4. Decomposition "flip gain" figures that used C-B as the momentum leg - **revised**;
   see `decomposition_corrected.csv`.

## Outstanding correctness issues

- Independent market-price verification of the XAGUSD 2026-01-01 bar is unavailable
  in this environment.
- Synchronized calendar-time block inference is deferred by scope.

No new strategies were introduced and no strategy definition was changed.

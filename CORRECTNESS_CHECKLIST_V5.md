# Correctness checklist v5

| Item | Status | Evidence |
|---|---|---|
| Repository verified (remote, branch, HEAD, clean tree) | done | 236b378 |
| Baseline tests recorded | done | 37 passed |
| Legacy placebo bias demonstrated | done | selection on `triggered` + `days_to_repeat`; legacy summary kept only as a labelled fixture |
| Corrected global permutation benchmark | done | `placebo_global_summary.csv` (10,000 sims) |
| Corrected stratified benchmark | done | `placebo_stratified_summary.csv` (10,000 sims) |
| Corrected causal benchmark | done | `placebo_causal_summary.csv` (min history 50, 387 eligible, 52 warm-up excluded) |
| >= 10,000 primary simulations | done | `placebo_simulation_results.csv` = 10,000 rows |
| Holding-duration matching | done | `holding_duration_comparison.csv`; config 163 early exits, 276 full holds |
| No recipient-specific future information | done | assignment is a permutation of a fixed vector (tested) |
| Extreme-event direction errors corrected | done | audit now 0.0 error on all three events |
| All matched opportunities reconciled | done | `execution_reconciliation.csv`: 439 x 3, max error 3.55e-15 pp |
| Point estimates from the sample | done | `statistical_estimates_corrected.csv` (B-A event +0.186694) |
| Matching bootstrap CIs | done | cluster bootstrap, 10,000 reps, seed 5 |
| Null-centered hypothesis tests | done | `statistical_test_results.csv` |
| Multiple-testing correction | done | BH q = 0.385 for all six |
| Production execution standardized | partially | one `Account` (production) + one independent reference engine; `event_return` uses the shared leg logic |
| Bankruptcy regression | done | existing test (`test_no_trades_after_wipeout`) |
| Event causality tests | done | `test_causality.py` |
| Decomposition identities | done | exact identity C = (1+B)(1+m)-1, max error 1.8e-15 |
| Tail metrics verified | done | historical A/B/C means and ES95 reproduced |
| Concentration verified | done | top-3 98.79 %; excl. top-3 B-A +0.002267, C-B -0.010902 |
| New regression tests | done | `tests/test_correctness_v5.py` (22 passed) |
| Full-dataset integration checks | done | `scripts/abc_correctness.py` on all 439 positions |
| Automated output verification | done | `python scripts/verify_correctness_outputs.py` -> PASS |
| Reports reconcile with CSVs | done | all figures generated from `results/abc_correctness_v5/` |

Not done in this assignment (documented, not claimed): portfolio simulation,
walk-forward, PSR/DSR, synchronized calendar-time inference, charts. These belong
to Assignments 2-3 per the brief; the corresponding reports
(RANDOMIZED_EXIT_VALIDATION.md, EXTREME_EVENT_RECONCILIATION.md,
STATISTICAL_CORRECTNESS_REPORT.md) are included and summarise the completed
evidence.

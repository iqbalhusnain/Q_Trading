# Assignment 2A verdict

ENGINEERING: PASS
- Reusable engine implemented (orders, fills, positions, cash/equity, costs, runner).
- Legacy spread-cost defect corrected with the exact required fixture.
- 112 tests passed, 0 failed, 0 skipped (existing suites plus new engine,
  accounting and legacy-cost tests).
- Independent reference reconciliation: 1,000 sequences, 60,000 fills, max discrepancy
  <= 1e-9, 0 failures.
- Remote verification: production source, tests and results pushed to origin/main.

LIMITATIONS
- Single instrument; quote-currency accounting only; simplified margin model;
  no financing/swap; no strategy or portfolio layer (later assignments).

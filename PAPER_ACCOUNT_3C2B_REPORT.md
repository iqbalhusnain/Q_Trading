# Assignment 3C.2B Report (partial)

Baseline: `03f76e0264067820a0b47b291e2c0cdb298f7dc8` (Phase 1 accepted)

## Phase 1 (completed, committed 03f76e0)
- Fixed 4 FX causality cases (space-separated future ts, missing non-USD FX timestamp/date, HISTORICAL_REPLAY same-day D1 decision FX, future FX on existing-position mark). See `tests/test_paper_fx_causality.py`.

## Additional FX corrections (this session)
- Contradictory timestamp fields (`source_ts` vs `fx_source_ts`) rejected.
- Incorrect FX conversion rate rejected (derived from source price + direction; tolerance 1e-9).
- Timestamp embedded in `source_date` rejected/parsed (no truncation-based acceptance).
- Evidence: `tests/test_paper_fx_causality.py` (7 passed).

## Coordinator
- Implemented `PortfolioCoordinator` in `src/qtrading/paper/portfolio.py` (real class, not facade-only). Uses `PortfolioAccount` (authoritative), DB staging/fills, FX/valuation helpers, and StrategyCInstrument state objects.
- Focused tests: `tests/test_paper_portfolio_coordinator.py` (4 passed): multiple instruments sharing one account/common snapshot, deterministic input-order independence, gross exposure cap binding, restart consistency.

## Not completed
- Full StrategyCInstrument event-loop integration (coordinator currently drives fills + minimal state updates; needs deeper wiring/refactor for full production parity).
- Synthetic demo `scripts/demo_paper_portfolio.py`, chronological ledger, independent reconciliation, flip-sizing/restart full evidence, full required test matrix.
- Full repo test run after this coordinator commit (targeted paper suites passed: 69 passed, 2 warnings).

## Status
- **3C.2B: FAIL / PARTIAL** (Phase 1 + core coordinator skeleton + FX fixes done; full demo/integration/evidence incomplete).
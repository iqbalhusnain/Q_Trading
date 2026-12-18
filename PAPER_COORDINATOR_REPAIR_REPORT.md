# PAPER_COORDINATOR_REPAIR_REPORT (3C.2B.2 partial)

## Scope
Repaired PortfolioCoordinator so the exact required synthetic EURUSD lifecycle reproduction passes through the coordinator public interface (`on_open` / `process_pending` / `on_completed_bar`) with no manual PendingAction/signal/regime injection.

## Confirmed defect before fix
- Standalone `StrategyCInstrument.feed_bar` on the exact 633-bar synthetic sequence produced **4 fills**.
- `PortfolioCoordinator` produced **0 fills** and remained `PENDING_ENTRY` (canonical entry pending action not consumed).

## Fixes
- `src/qtrading/paper/portfolio.py`
  - `on_open`: consume canonical `PENDING_ENTRY`/pending_actions (`action=entry`, due_bar, string side), not fabricated state fields.
  - `on_open`: flip handling uses canonical pending `flip` action + due_bar; generates close then momentum open; clears consumed pending actions.
  - `process_pending`: blocks momentum open when corresponding flip close fails (no momentum on failed close).
  - `_apply_strategy_state`: signed position qty invariant (`long=+qty`, `short=-qty`) kept in sync on entry/flip_open; scheduled exit preserved across flip.
  - Existing 3C.2B.1 fixes retained (canonical on_open fields, HOLD_BARS, state sync, no fabricated FX injection).
- `tests/test_paper_coordinator_real_lifecycle.py`
  - Exact 633-bar EURUSD synthetic reproduction (standalone vs coordinator).
  - Independent financial reconciliation: 4 fills, 1 parent, final equity `100003.3610237302` (max discrepancy `1e-6`).
  - Signed qty invariant asserted after every bar.
  - 7 restart checkpoints (bars 610,611,613,614,630,631,632): fresh objects + restore + continue == uninterrupted.
- `tests/test_paper_portfolio_coordinator.py`
  - Replaced weak exposure-cap test with binding deterministic cases (full-cap rejection and partial-cap sizing).

## Evidence (this session)
- `tests/test_paper_coordinator_real_lifecycle.py`: **2 passed**
- `tests/test_paper_portfolio_coordinator.py tests/test_paper_coordinator_repairs.py tests/test_paper_coordinator_real_lifecycle.py`: **9 passed**
- Targeted paper subset (`3c2/3c2a/3c2a_final/fx/portfolio/repairs/real_lifecycle`): **48 passed, 2 warnings**
- Full repo suite: **301 passed, 2 warnings** (`python -m pytest -q`)
- Evidence JSON: `results/paper_trading_3c2b/repair_evidence.json`

## Not PASS / remaining (3C.2B still incomplete)
- Full synthetic portfolio demo script/table with chronological ledger and independent reconciliation evidence pack for required 3C.2B scenario.
- Full coordinator/StrategyC event-loop parity proof beyond this exact synthetic scenario.
- Full required 3C.2B test matrix and final report evidence.
- 3C.3+ (independent verifier, historical replay into SQLite, corruption suite, full crash-recovery matrix, backup/restore automation).
- No MT5 integration/dashboard/launchers/prospective activation.

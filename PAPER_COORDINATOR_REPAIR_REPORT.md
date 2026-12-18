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


## 3C.2B.3 Final coordinator integrity repairs (baseline 6ee37fc)

### Defect 1 - atomic strategy/financial persistence
- Failed before (independent repro): crash/trigger between fill commit and strategy persistence left account position -3365.779447204384 / strategy PENDING_ENTRY qty 0 / fills=1.
- Fix: `PortfolioAccount.apply_fill` supports `manage_tx` + `before_commit`; coordinator speculatively applies strategy state and persists strategy state in the same DB transaction as the financial fill; on failure restores in-memory strategy and relies on DB rollback/reload. Pending actions are consumed on confirmed execution (flip -> `flip_open_pending` marker) so interruption between flip legs resumes without duplicate fills.
- Passed after (failure injection): A fresh entry, B reversal closure, C momentum open (between flip legs), D scheduled liquidation, E shared-open exit+reentry. Each case: immediate in-memory == reopened DB state; no half-applied event; resume from failed bar produced same fills/state as uninterrupted.

### Defect 2 - shared-open re-entry stale signal metadata
- Failed before: after shared-open exit+reentry (bar 631) coordinator kept original_signal_bar=610 / original_signal_direction=+1, blocking valid second-parent flip.
- Fix: entry pending action carries canonical signal metadata; `_apply_strategy_state` applies it on confirmed entry and clears flip fields; flip pending action transformed to resumable `flip_open_pending` only after confirmed flip close.
- Passed after: extended synthetic fixture (through bar 652) produced 8 fills / 2 completed parents. Second entry metadata: original_signal_bar=630, original_signal_direction=-1, scheduled_exit_bar=651, current_parent_id=2. Restart after shared-open handover (631) and during second momentum leg (634) matched uninterrupted.

### Defect 3 - missing/invalid bid/ask must never be fabricated
- Failed before: missing bid/ask fabricated from `open` (zero spread), producing a confirmed fill/position.
- Fix: `on_open` requires explicit valid bid/ask (no open fallback), rejects missing/nonfinite/nonpositive/crossed/invalid/future timestamp/stale-under-policy; records durable `accounting_incidents` quote incident; leaves pending actions unconsumed so overdue actions execute at first valid quote.
- Passed after: missing bid+ask produced no fill/position/cash change + durable incident; subsequent valid quote executed; duplicate delivery did not double-fill. Invalid cases rejected (missing bid, missing ask, NaN, inf, zero, negative, crossed, future timestamp).

### Evidence
- `results/paper_trading_3c2b/integrity_evidence.json`
- New tests: `tests/test_paper_coordinator_integrity.py` (9 passed)
- Targeted regression: 39 passed, 2 warnings
- Full repo: 310 passed, 2 warnings

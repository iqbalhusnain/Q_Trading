# Paper Trading Progress

Status values: `NOT STARTED` | `IN PROGRESS` | `PASS` | `FAIL` | `BLOCKED`

## Milestones

| Milestone | Status | Notes |
|---|---|---|
| 3A â€” Remaining timing correction and frozen paper protocol | PASS | Fixed portfolio replay gross-exposure cap to use decision-time (prev-bar/prev-FX) exposure during sequential entry sizing; added regression tests. Frozen historical portfolio results unchanged. Protocol frozen in `docs/PAPER_TRADING_PROTOCOL_V1.md`. |
| 3B and 3B.1 | PASS | Production Strategy C engine, correctness repairs and historical parity. |
| 3C.1 through 3C.2B.5 | PASS | SQLite persistence, simulated accounting, coordinator and synthetic demonstration. |
| 3C.3 | PASS | Standalone independent account verification and coordinator hardening. |
| 3C.4 | PASS | Complete historical replay through the persistent account. |
| 3C.5 | NOT STARTED | Crash recovery, corruption detection and backup. |
| 3D | NOT STARTED | Read-only MT5 market data. |
| 3E | NOT STARTED | Paper runtime, scheduling and reconciliation. |
| 3F | NOT STARTED | Dashboard, Windows launchers and readiness assessment. |

The dated entries below retain the historical record. Use the latest milestone for continuation.

## 3A verification evidence (completed this session)

- **Timing correction (engineering only):** `scripts/portfolio_replay_2c.py` now computes decision-time gross exposure (`gross_for_cap_usd`, previous available bar/FX) and uses it for sequential entry cap checks (`gross_before` for each simultaneous entry). Same-day mark gross remains for end-of-day valuation. Execution-time fill FX remains previous-close decision FX (causal). Added exported fields `gross_exposure_decision_usd` / `gross_for_cap_usd` to fills for audit.
- **Regression tests added:** `tests/test_portfolio_timing_3a.py` (6 tests) covers simultaneous entries/common snapshot, existing positions, binding gross-limit behavior under future same-day close perturbation, simultaneous exit+entry same day, Strategy C flip future same-day close/FX perturbation, and future same-day FX perturbation (no effect on opening qty/cashflows).
- **Verification:** `python scripts/check_portfolio_2c.py` PASS (A/B/C final equity reconstructed; max daily equity recon error 7.28e-11 / 8.73e-11 / 5.82e-11 USD; 0 identity mismatches; 0 open; corruption PASS). `python -m pytest tests/test_portfolio_timing_3a.py tests/test_portfolio_2c.py tests/test_strategy_c.py tests/test_verifier_c.py tests/test_strategy_b.py tests/test_verifier_ab.py tests/test_strategy_execution.py tests/test_execution_accounting.py -q` => **42 passed, 2 warnings**.
- **Frozen historical portfolio impact:** NO CHANGE to frozen 2C summary metrics. A/B/C ending 105632.330325 / 106853.041911 / 112109.618059 USD; net 5632.33 / 6853.04 / 12109.62 USD; max DD -6.68% / -5.67% / -1.44%; fills 878/976/1204; skipped 0. Core fill qty/price/realized/cash/equity/FX columns identical to committed `e98f8ea` (max diff 0.0); only new audit columns added.
- **Protocol frozen:** `docs/PAPER_TRADING_PROTOCOL_V1.md` created (strategy/rules/FX/cost/missed-execution/restart/evaluation/safety). Prospective observation start timestamp NOT set.

## Exact continuation instructions (resume at 3B)

1. **Do not** change frozen strategy/signal/regime/entry/flip/holding/allocation/universe/cost rules. Read `docs/PAPER_TRADING_PROTOCOL_V1.md`, `docs/PORTFOLIO_PROTOCOL_2C.md`, `FINAL_PORTFOLIO_DECISION.md`, `scripts/strategy_execution.py`, `src/qtrading/execution/engine.py`, `scripts/mr_alpha.py`.
2. Create `src/qtrading/paper/` (or equivalent) with a production Strategy C state machine that reuses verified crossing/regime/eligibility logic (extract shared pure functions; do not duplicate formulas). States: `FLAT, PENDING_ENTRY, REVERSAL, PENDING_FLIP, MOMENTUM, PENDING_EXIT, CLOSED`. Enforce: one active parent per instrument; scheduled liquidation before fresh same-open entry; first qualifying same-direction repeat flip only when execution before scheduled liquidation; close reversal before opening momentum; momentum sized from actual post-close sleeve equity; ignore additional crossings during momentum; never extend holding period; boundary at b+20 preserved (no flip on expiring parent bar); instrument trading bars counted (not calendar days).
3. Build a historical clock/market-data adapter feeding completed D1 bars/quotes into the same production state machine. Add parity tests reconciling to verified ledgers (`results/strategy_execution_v2/*`, historical reference): 439 parents, 163 flips, 276 no-flip, 1204 fills, original parent keys/execution bars, holding periods, directions, post-close flip sizing. Do not hardcode targets.
4. Only after 3B parity passes: 3C SQLite/persistence/accounting/independent verifier; 3D read-only MT5 adapter (no `order_send`/position modification, must be incapable of broker orders) + scheduler; 3E dashboard/notifications; 3F installers/recovery/readiness. Commit each milestone separately. Keep operational DB/private market data out of Git.
5. Safety gate every milestone: no broker order submission path; tests proving no broker order submission. Do not declare READY FOR PROSPECTIVE PAPER OBSERVATION unless actual MT5 integration is tested. Do not start prospective observation on synthetic/historical data.

## Blockers / external dependencies

- Actual MT5 terminal + Python `MetaTrader5` package + broker symbol availability required for 3D live integration tests; not executed this session.
- `results/strategy_execution_v2/run.log`, `results/strategy_execution_v2/run_b.log`, `results/strategy_execution_v2_pre_fix/` are untracked local leftovers (not committed).


## 3B - Production Strategy C engine and historical parity
- Status: COMPLETE (local, pending commit)
- Implemented production event-driven Strategy C engine in `src/qtrading/paper/` (`state.py`, `indicators.py`, `strategy_c.py`, `historical_clock.py`).
- Decisions are generated from raw market data only (no reference ledger inputs). Reference ledgers used only by checker.
- Replay/parity outputs: `results/paper_trading_3b/`.
- Parity: parents 439, flipped 163, no-flip 276, fills 1204; exact key/entry/exit/side/flip-field match; max return diff 0.0 pp (<=1e-8 pp).
- USD portfolio integration (newly generated fills through verified portfolio replay): daily equity path max abs diff 1.46e-11 USD; ending equity 112109.618059 USD.
- Next: 3C (SQLite persistence/OMS/ledger) per master plan. Do not start prospective trading.


## 3B.1 - Production engine correctness repairs
- Status: COMPLETE (local, pending commit)
- Repaired sequencing: `on_session_open` accepts quote without current-session close; `on_bar_close` is canonical causal decision path; `feed_bar` uses production `session_open -> bar_close`; replay uses raw OHLC only (no injected z/regime).
- Repaired fill confirmation: staged/simulated/confirmed fill flow; idempotent `on_fill`; unknown fill rejection; flip confirms close before momentum open; momentum sizing uses confirmed post-close equity.
- Repaired state recovery: restores engine fill objects/IDs, pending orders, processed fill keys, deterministic counters.
- Repaired verifier: strict real checker with alt dirs, mandatory checks, nonzero on any failure; real corruption-fixture tests.
- Reconciliation (repaired production path): 439 parents / 163 flipped / 276 no-flip / 1204 fills; max return diff 0.0 pp; USD integration 15912 days, ending 112109.618059 USD, max abs diff 1.46e-11 USD.
- Artifacts: `PAPER_ENGINE_REPAIR_3B1.md`, `results/paper_trading_3b1/`.
- Next: 3C (SQLite persistence/OMS/ledger). Do not start MT5 integration/dashboard.


## 3C.1 - Fill correctness repairs and SQLite schema (COMPLETE)
- Status: COMPLETE (3C.1 only; 3C.2+ not started)
- Engine fill-safety fixes (`src/qtrading/paper/strategy_c.py`):
  - Canonical fill identity (`account_run_id + symbol + parent_id + order_id + fill_id`) with payload comparison.
  - `on_fill` / `_confirm_sim_fill` validate both paths consistently: identical confirmed fill = duplicate no-op; existing identity + different payload = rejected conflict; unknown order rejected; previously rejected order cannot accept fill; completed order cannot receive new fill ID (full-fill-only); wrong symbol/parent/direction/quantity rejected; invalid/nonfinite/nonpositive price rejected; confirmation must match valid pending order.
  - Rejected confirmations record in-memory incidents and never mutate financial state / never insert confirmed fills.
  - Interrupted flip recovery: if reversal close already confirmed but momentum not, resumes momentum once (no double close / no duplicate momentum).
- Tests strengthened:
  - `tests/test_paper_3b1_repairs.py::test_rejected_entry_leaves_no_position` deterministic rejection fixture (rejection recorded, no position/parent/cash/fee mutation, pending resolved, subsequent entry possible).
  - `tests/test_paper_3c1.py` strengthened: exact interrupted-flip recovery (`len(mom)==1`, `got_ids==ref_ids`) compares execution bars/prices/quantities/order IDs/fill IDs/parent fields/returns/final financial state; added synthetic interruption fixture (no private historical data) continuing via public event interface.
- SQLite foundation (`src/qtrading/paper/database.py`, `src/qtrading/paper/migrations.py`, `PAPER_DATABASE_SPEC.md`):
  - stdlib `sqlite3` + `pathlib`; versioned migrations (schema v1); WAL, `synchronous=FULL`, FK enforcement per connection, busy timeout.
  - Tables: schema_migrations, db_metadata, account_runs, account_config, instruments, market_observations, signals, strategy_states, parent_trades, pending_actions, orders, fills, positions, cash_ledger, fx_observations, position_marks, daily_equity, accounting_incidents, processed_events, reconciliation_results, application_heartbeats, writer_locks.
  - Unique durable fill identity `(account_run_id,symbol,parent_id,order_id,fill_id)` + one confirmed fill per simulated order.
  - Environment isolation (SYNTHETIC_TEST/HISTORICAL_REPLAY/PROSPECTIVE_PAPER), account-run isolation, single-writer lock with stale-lock recovery.
  - Durable incidents recorded for unknown/conflicting/rejected/invalid confirmation paths; rejected invalid fills not inserted as confirmed fills; duplicate processed events harmless after restart.
- Tests added: `tests/test_paper_database.py`, `tests/test_paper_fill_persistence.py` (real temp file-backed SQLite DBs; includes separate-process single-writer contention and unexpected-termination writer-lock recovery; duplicate after restart; integrity checks).
- NOT DONE (resume at 3C.2): persistent USD account/OMS/ledger/portfolio/valuation/reconciliation, independent account verifier (`scripts/check_paper_account.py`), historical portfolio replay into isolated SQLite DB + parity vs `results/portfolio_2c/*`, crash-recovery subprocess checkpoints, backup/restore automation, 3C.3-3C.5 docs/evidence.
- Safety: no MT5 integration/dashboard/launchers/prospective observation; no broker order submission; DB/WAL/SHM/private runtime artifacts gitignored.

## 3C.2 - Persistent USD portfolio account and order management (PARTIAL)
- Status: PARTIAL (core 3C.2 risk fixes + account foundation committed; full 3C.2 acceptance not complete)
- Completed:
  - DB migration v2: accounting columns + ux_fills_one_per_order unique index (DB-level full-fill invariant).
  - database.record_fill() authoritative-field comparison (payload JSON audit-only), missing-parent rejection, account-wide order identity support, savepoint-aware transactions for outer atomic accounting.
  - order_manager.account_order_id() deterministic account-wide IDs ({symbol}|{local_order_id}) with local IDs preserved.
  - New modules: src/qtrading/paper/account.py (PortfolioAccount create/open/reload/apply_fill atomic accounting, daily valuation persistence), aluation.py, portfolio.py, ledger.py, order_manager.py.
  - Tests: 	ests/test_paper_account_3c2.py (schema v2, cross-instrument same-parent order collision, authoritative-field conflict despite unchanged payload, missing-parent rejection, atomic rollback, reopen without reset, long-profit accounting+restart, duplicate fill after reopen no double-apply).
  - Evidence/spec: PAPER_ACCOUNT_SPEC.md, PAPER_ACCOUNT_3C2_REPORT.md, 
esults/paper_trading_3c2/synthetic_demo_summary.json.
- NOT DONE (resume at 3C.2 completion / 3C.3): full 28-instrument StrategyC->persistent portfolio coordinator integration, full required 34-case deterministic matrix, end-to-end synthetic portfolio demo with all required instruments/flip/restart table, full historical replay into SQLite, independent account verifier, backup/restore, corruption suite, 3C.3+ deliverables.
- Safety: no MT5/dashboard/launchers/prospective activation; no broker order submission.

## 2026-04-08 - Assignment 3C.2A (accounting correctness corrections, partial)

Baseline: 6878f30a2a1e71f916fa431528581f28b2f3171d (3C.2 partial).

### Corrections implemented
- Defect 1 (post-fill equity): apply_fill computes equity_after = cash_after + sum(unrealized_usd_all_open_positions) using execution-time bid/ask for filled symbol and contemporaneous marks for other open positions (liquidation-side valuation). Risk-increasing fills rejected when valuation incomplete (equity_after=None, status stored); risk-reducing fills may proceed but do not substitute cash for equity.
- Defect 2 (position marks): record_daily_valuation persists instrument bid/ask/liquidation mark, qty, avg entry, multiplier, quote currency, quote-to-USD rate, FX source symbol/price/timestamp, instrument obs timestamp, valuation timestamp/purpose, unrealized P&L. Repeated same valuation event/purpose deduped.
- Defect 3 (parent lifecycle): parent_trades upsert preserves original entry/lifecycle fields; explicit lifecycle columns added (schema v3). Flip/restart/final-exit updates do not overwrite original entry metadata.
- Defect 4 (authoritative FX validation): record_fill canonical identity includes FX rate/source/ts/direction + financial fields; future FX observations rejected; conflicting FX redelivery rejected + incident recorded; legacy schema-v2 rows compared by common keys.
- Defect 5 (rollback consistency): apply_fill/record_daily_valuation use snapshot + explicit outer BEGIN/COMMIT/ROLLBACK + reload-on-failure so in-memory object matches DB after rollback.

### Evidence / tests
- New: tests/test_paper_account_3c2a.py (10 passed).
- Targeted regression: tests/test_paper_database.py tests/test_paper_fill_persistence.py tests/test_paper_3c1.py tests/test_paper_3b1_repairs.py tests/test_paper_account_3c2.py tests/test_paper_account_3c2a.py = 54 passed, 2 warnings.
- Full repo suite: 271 passed, 2 warnings (python -m pytest -q, 2026-04-08).
- Evidence: results/paper_trading_3c2a/evidence_summary.json.

### Limitations (3C.2A)
- Only 1 deterministic DB fault-injection point exercised (cash-ledger trigger) proving rollback object/DB consistency; assignment requested 8 specific injection points - incomplete.
- No failed-before pre-fix artifact captured; passing-after evidence only.
- 3C.2 still incomplete overall (no StrategyC->portfolio coordinator, no 34-case matrix, no full synthetic demo table, no historical replay/verifier/backup automation).
- No MT5/dashboard/launchers/prospective activation.

### Final repairs (baseline fd1a362 -> this commit)
- Fixed reviewer-reproduced defects: (1) missing bid/ask no longer fallback to execution price (risk-increasing rejected as incomplete); (2) missing non-USD FX no longer defaults to 1.0 (USD identity only for USD-quoted symbols); (3) future intraday FX timestamps rejected (precise source_ts preferred, no intraday precision discarded) with durable incident; (4) rejection incidents persisted durably after financial rollback (deduped).
- Added `tests/test_paper_account_3c2a_final.py` (14 passed): 4 defect regressions + 8 rollback fault-injection points (all passed; object/DB consistent, reopen identical, retry once).
- Evidence: `results/paper_trading_3c2a/final_evidence.json`.
- Full repo suite: **285 passed, 2 warnings** (`python -m pytest -q`, 2026-04-08).

### Phase 1 FX causality correction (3C.2B, partial)
- Added shared FX/timestamp validation (`parse_ts_utc`, `validate_fx_observation`) in `src/qtrading/paper/valuation.py`; wired into `database.record_fill()` and `PortfolioAccount._compute_equity_after()` (execution FX + existing-position mark FX).
- Fixes reviewer cases: (A) space-separated future timestamp rejected; (B) missing non-USD FX timestamp/date rejected; (C) HISTORICAL_REPLAY same-day D1 decision FX rejected (strictly previous close required); (D) future FX on existing-position valuation mark rejected for risk-increasing entry.
- Regression: `tests/test_paper_fx_causality.py` (4 passed). Targeted 3C.2A suites still passing after fixture timestamp updates.
- Phase 2-7 (coordinator/synthetic portfolio/full 3C.2B demo/tests/report) NOT completed in this session.

- Additional FX validation fixes: contradictory timestamp fields rejected; FX rate validated against source price+direction; timestamp embedded in source_date rejected/parsed. (`tests/test_paper_fx_causality.py` 7 passed)

### Phase 2 (partial, this session)
- Replaced facade-only `src/qtrading/paper/portfolio.py` with real `PortfolioCoordinator` (shared account, deterministic pending-action processing, common equity snapshot, gross-cap incremental enforcement, DB-staged orders + PortfolioAccount fills, restart via account reload).
- Added `tests/test_paper_portfolio_coordinator.py` (4 passed): common snapshot/multi-instrument, deterministic order independence, gross cap, restart consistency.
- Targeted paper regression: 69 passed, 2 warnings.
- Not completed: full StrategyC event-loop integration, `scripts/demo_paper_portfolio.py`, full chronological reconciliation/demo evidence, full 3C.2B required test matrix/report evidence, full repo rerun.

### 3C.2B.2 repair (partial, this session)
- Fixed `PortfolioCoordinator` canonical lifecycle consumption for the exact required synthetic EURUSD reproduction (633 bars): standalone `StrategyCInstrument` 4 fills vs coordinator now 4 fills (was 0 / stuck PENDING_ENTRY).
- `on_open` consumes canonical `PENDING_ENTRY`/pending_actions (string side, due_bar, order IDs) and canonical flip pending action; `process_pending` blocks momentum open when flip close fails.
- Signed qty invariant enforced (`strategy_state.position_qty == portfolio_account.positions[symbol].quantity`) and checked every bar in the lifecycle test.
- Independent financial reconciliation (exact scenario): 4 fills, 1 parent, final equity `100003.3610237302` (max discrepancy `1e-6`).
- Restart recovery: 7 checkpoints (610,611,613,614,630,631,632) with fresh objects/restore == uninterrupted.
- Replaced weak exposure-cap test with binding deterministic cases.
- Tests: `tests/test_paper_coordinator_real_lifecycle.py` 2 passed; coordinator repairs/portfolio/lifecycle set 9 passed; targeted paper subset 48 passed, 2 warnings. Full repo suite: **301 passed, 2 warnings** (`python -m pytest -q`).
- Evidence: `PAPER_COORDINATOR_REPAIR_REPORT.md`, `results/paper_trading_3c2b/repair_evidence.json`.

### 3C.2B.3 final coordinator integrity repairs (this session)
- Baseline: `6ee37fc4eade4e327054efa89ffa003ae5924d55`.
- Defect 1 fixed: fill + strategy-state persistence is atomic (same SQLite transaction via `apply_fill` `before_commit`); on injected strategy-persistence failure no half-applied event remains. Failure injection passed for fresh entry, reversal closure, momentum open (between flip legs), scheduled liquidation, shared-open exit+reentry; resume safe with no duplicate fills.
- Defect 2 fixed: shared-open reentry transfers canonical signal metadata on confirmed entry (no stale 610/+1 carryover). Extended synthetic fixture through bar 652: 8 fills, 2 completed parents, final cash 99997.31495254203 USD reconciled to arithmetic; restart after shared-open handover (631) and during second momentum leg (634) matched uninterrupted.
- Defect 3 fixed: `on_open` rejects missing/invalid/crossed/nonfinite/nonpositive/future/stale-policy quotes (no fabrication from open), records durable accounting incident, preserves pending action for first valid quote.
- Tests: `tests/test_paper_coordinator_integrity.py` 9 passed; targeted regression 39 passed (2 warnings); full repo 310 passed, 2 warnings.
- Evidence: `results/paper_trading_3c2b/integrity_evidence.json`, `PAPER_COORDINATOR_REPAIR_REPORT.md`.

### Next step
- Complete remaining 3C.2B evidence/demo (chronological ledger + full synthetic scenario evidence pack), full coordinator/StrategyC parity proof beyond this exact case, then 3C.3. No MT5/dashboard/backup/prospective activation.

## 2026-12-26 - Assignment 3C.2B.4 (quote causality + decision-time valuation/exposure controls + synthetic demo)

Baseline HEAD at start: `8374d7a0add42b999117553afb6a3cbc3587002d`.

### Part 1 - Quote causality
- `PortfolioCoordinator.on_open` validates quote availability against actual execution event time (`ts_utc` / `event_ts_utc`) before staging; wall clock is not used.
- Rejects missing/malformed/future quote timestamps and malformed/missing execution timestamps. Configurable staleness bound (`max_quote_staleness_sec`) is evaluated against event time. Timestamps normalized to UTC (tz-aware required; naive rejected as ambiguous).
- Durable `accounting_incidents` recorded (quote_causality/reason-specific); pending canonical actions and financial state preserved on rejection. A subsequent valid quote executes exactly once.
- `process_pending` revalidates preserved pending actions against its execution `ts_utc` (prevents stale staged actions from bypassing event-time checks).
- `PendingAction` carries `quote_ts_utc` and `event_ts_utc`; legacy pending actions remain compatible.
- Tests: `tests/test_paper_quote_causality.py` (9 passed) covering required failing-before/passing-after case (2021-09-03 exec vs 2021-09-04 quote), 1s-ahead, missing/malformed, tz-equivalent, identical, stale, delayed valid + duplicate, mocked wall clocks, and all four execution paths (entry, flip_close, flip_open, scheduled exit).

### Part 2 - Decision-time valuation / exposure controls
- `_validate_position_mark` independently validates existing-position decision-time marks (bid/ask presence/finite/positive/non-crossed, mark_ts not in future/stale-vs-event) and conversion FX (identity USD only; non-USD requires explicit source/rate/timestamp, no FX=1.0 fallback, no entry-price substitution).
- `_valuation_state` / `process_pending` block new risk-increasing allocations when valuation is incomplete and record durable `incomplete_decision_valuation` + per-symbol incidents (`blocked_new_allocation`). Incomplete-valuation opens remain retryable; terminal cap rejections consume canonical actions (and release blocked `PENDING_ENTRY` / `PENDING_FLIP` state).
- Risk-reducing liquidations (exit/flip_close) still execute with actual execution prices; no cash substituted for equity and no fabricated marks.
- `_equity_snapshot` / `_gross_exposure_usd` now raise on incomplete valuation instead of silently skipping marks or falling back to entry prices.
- Tests: `tests/test_paper_exposure_controls.py` (17 passed) covering missing mark, missing non-USD FX, invalid/stale/future mark, true unrealized loss/profit capacity, binding 1.0x gross cap, partial-cap fill, simultaneous exits/entries, and the required failing-before/passing-after missing-mark case.

### Part 3 - Synthetic multi-instrument portfolio demo
- `scripts/demo_paper_portfolio.py` drives real `PortfolioCoordinator` + `StrategyCInstrument` + `PortfolioAccount` (SQLite) over deterministic synthetic 860-bar data (EURUSD, USDJPY, EURCHF, XAUUSD, AUDCAD; no MT5, no optimization).
- Covers long/short reversals, confirmed reversal liquidation then momentum, shared-open liquidation/re-entry, multiple simultaneous entries, non-USD FX (USDJPY inverse, EURCHF->USDCHF inverse, AUDCAD->USDCAD inverse), metal multiplier (XAUUSD 100), unequal spreads, daily MTM with no fills, binding gross-exposure cap, restart during open position, restart between flip legs (controlled mid-flip persistence window), and duplicate event delivery.
- Independent first-principles ledger reconciles qty/price/realized/cash/equity/FX/sleeves; discrepancies <= 1e-6 USD (observed max 1.8189894035458565e-12). Uninterrupted vs restart ledgers identical (max discrepancy 0.0).

### Verification
- `tests/test_paper_quote_causality.py tests/test_paper_exposure_controls.py tests/test_paper_coordinator_integrity.py tests/test_paper_coordinator_real_lifecycle.py`: 37 passed, 2 dependency warnings.
- Full repo: `336 passed, 2 warnings` (`python -m pytest -q`).
- Preserved 8-fill lifecycle values unchanged: final equity `100003.3610237302` (and cash `99997.31495254203` in the extended 8-fill fixture).
- Evidence: `results/paper_trading_3c2b/` (synthetic_fills.csv, synthetic_daily_equity.csv, synthetic_reconciliation.csv, restart_comparison.csv, quote_causality_tests.csv, exposure_control_tests.csv, acceptance_summary.json, repair_evidence.json).

## 2026-12-27 - Assignment 3C.2B.5 (decision marks and restart verification)

Baseline `3ba27121f0b8b212773ddf5a73c6f8d2a9d542d4`. Seven new regression cases failed before repair.

- With a 60-second freshness limit, an undated EURUSD mark allowed a USDJPY buy of 3567.82794861814 units. Existing positions now require a nonblank `mark_ts`, `instrument_obs_ts` or `observation_ts` even when the maximum age is unset. Missing time produces `missing_mark_timestamp` and a durable incomplete valuation incident. Risk-reducing liquidation remains possible. The demo uses the previous completed synthetic close at 23:59:59 UTC.
- Six independent single-field SQLite corruptions passed the previous restart comparison. The verifier now reads orders and compares order IDs, confirmed fill IDs, fill IDs and execution timestamps exactly, alongside local IDs and fill event identity. Identity mismatches report the section, row, field and both values even when the monetary discrepancy is zero.
- Added production-backed tests for missing, null and blank timestamps, alternate timestamp fields, UTC offset normalization, the inclusive age boundary, retry, incident persistence, liquidation and SQLite corruption. Updated successful valuation fixtures to supply observation times.

### Verification - PASS

- Full suite `python -m pytest -q` completed with 347 passed and two dependency deprecation warnings (AnyIO and Dash).
- `python scripts/demo_paper_portfolio.py` with isolated work and output directories passed. Both databases had 5 traded instruments, 12 parents, 26 fills, 860 daily observations, 240 marks and ending equity 98493.38390037818 USD. All 860 date/equity pairs in each database matched the reviewed CSV exactly. All six generated CSVs matched the tracked reports after newline normalization.
- Maximum independent daily equity discrepancy 0.0 USD, restart discrepancy 0.0 USD, maximum across all reconciliation fields 1.8189894035458565e-12 USD.
- Frozen strategy unchanged. Next assignment is 3C.3, independent SQLite accounting verification. No prospective observation started.

## 2026-12-27 - Assignment 3C.3 - PASS

Baseline `535838979cdcfb287d180524c506c9b8b7be33e0`. Reproduced all six failures before repair.

- Normalize and validate every decision timestamp alias. Release a blocked opening delivery for retry through the public coordinator, including across restart. Confirmed orders execute once.
- Compare deterministic columns across 18 tables. Deletion of cash entries, positions or processed events and altered fill FX source prices now fail comparison.
- Schema v4 adds session inputs with pre-execution strategy intents, quotes, prior marks and close observations. Daily evidence is transactional. New XAUUSD registrations use the existing multiplier of 100.
- `scripts/check_paper_account.py` independently replays both databases read-only. Missing legacy evidence returns UNVERIFIABLE. See `PAPER_ACCOUNT_SPEC.md` and `PAPER_ACCOUNT_RECONCILIATION.md` for scope, reproduction and limitations.
- Both runs reproduced five instruments, 12 completed parents, 26 fills, 860 valuations, 240 marks and zero open positions. Ending equity 98493.38390037818 USD. Maximum error 1.8189894035458565e-12 USD. Daily equity and restart discrepancies were zero. All three baseline synthetic CSVs matched. An additional 635-session check reconciled four open positions.
- 294/294 corruptions detected, 0 missed. Targeted pytest passed 62 tests. Full pytest passed 360 tests with two dependency warnings (AnyIO and Dash). No skips. Evidence is in `results/paper_trading_3c3/`.
- Next scope is 3C.4 historical replay through the persistent account. No historical replay, broker integration or prospective activation was started in 3C.3.

## 2026-12-27 - Assignment 3C.4 - PASS

Baseline `cc6def454f65409acc6b6c7247c9c3fd841b4b11`. See `docs/HISTORICAL_PAPER_REPLAY_3C4.md`, `PAPER_HISTORICAL_REPLAY_3C4.md`, `PAPER_HISTORICAL_RECONCILIATION_3C4.md` and `results/paper_trading_3c4/`.

- Replayed 242,039 observed D1 bars for 28 instruments from 1971-01-03 through 2026-12-08. Local sessions govern signals and holding periods. Raw histories and SQLite files stay local.
- Production Strategy C and persistent accounting matched all 439 parents (163 flipped), 1204 fills and 15912 daily valuations. No skipped fills. Ending equity 112109.61805902966 USD. Frozen reference 112109.61805902963 USD. Maximum daily equity error 5.820766091346741e-11 USD. The first rounding difference traces to CSV parsing of EURUSD parent 4.
- Independent verification matched every daily equity exactly for both accounts. Nine restart scenarios, 18 tables and zero deterministic mismatches. All historical references and frozen trading parameters preserved.
- Tests passed: 13 targeted, 373 full, 294 original corruption cases detected. Two existing dependency warnings. Fresh synthetic demo passed.
- Next scope is 3C.5 crash recovery, corruption detection and backup. No 3C.5 work, MT5 integration, dashboard or prospective activation started.

## 3C.5 checkpoint - durability, writer, corruption and backup tests
- Windows child termination matrix reconciled 18/18 against uninterrupted replay. Corrected shared entry, momentum and exit barriers reran successfully. No power-loss claim.
- Targeted database/recovery suite 45 passed. Initial full suite 405 passed and all 294 original corruptions detected. Verified live reader, writer exclusion, stale recovery, renewal, fencing and online restore tests.
- Three historical kills reached the intended barriers. Session 14900 committed on 2023-09-12. Continue from the existing qt3c5hist2 workspace. Momentum fallback review and final evidence pending.

## 3C.5 checkpoint - missing momentum sleeve
- Reproduced the fallback by removing the in-memory sleeve after a real reversal close. Replay incorrectly continued. The coordinator now requires an open sleeve. The regression passed and independently validated rollback to 634 committed sessions.
- Historical backup and isolated restore completed at session 14900. Continuation comparisons and final suite in progress.

## 3C.5 checkpoint - primary continuation
- Recovered account reached 15912 sessions with 1204 fills, zero open positions and USD 112109.61805902966. Do not replay the completed primary account. Restore continuation, independent ledger comparison and final tests pending.

## 3C.5 checkpoint - restored continuation
- Isolated restore reached session 15912 and the same fill count, cash and flat ending position. Await independent comparisons before acceptance.

## 3C.5 checkpoint - independent comparisons completed
- Both historical accounts matched the uninterrupted original across 18 tables with zero discrepancies. Daily equity error zero, maximum independent error USD 1.4551915228366852e-11. Both completed 439 parents including 163 flips and 8871 marks.
- Post-repair synthetic demo passed with 26 fills and 860 dates. Final full suite pending.

## 3C.5 verified - PASS
- Final full suite 406 passed, zero failures or skips, two dependency warnings. All 294 original corruption cases detected. Evidence in results/paper_trading_3c5 includes 18 crash barriers, 18 recovery corruption probes, 10 backup and restore checks and four writer tests.
- Post-fix synthetic baseline reproduced USD 98493.38390037818 with zero daily discrepancy. Historical backup 102899712 bytes. Both historical continuations independently matched the accepted 3C.4 account.
- Windows process death only. No physical power-loss assurance. See PAPER_ACCOUNT_RECOVERY_REPORT.md and PAPER_BACKUP_AND_RESTORE_GUIDE.md. Next assignment is 3D read-only market data. Not started.

## 3D prerequisite - durable momentum quarantine
Reproduced on a disposable bar-634 partial close. Before correction there were zero incidents and automatic opening on restart. The outer rollback now persists a blocked incident separately. Four targeted tests passed including missing and altered sleeves, repeated restart and intact continuation. Replay stays blocked pending explicit reconciliation.

## 3D checkpoint - adapter, cache and reconciliation
- Targeted 55 tests passed including duplicate momentum delivery, explicit reconciliation, mock safety and cache probes. Synthetic parity demo completed. Direct EXNESS terminal connectivity confirmed with installed Python package. Exact symbol discovery for all 28. Initial history stale, subsequent refresh detected revisions. Final overlap and repository suite pending.

## Assignment 3D - engineering PASS, terminal readiness FAIL
- Actual EXNESS adapter connected and mapped all 28 exactly. 59048 accepted D1 rows locally. Overlap 58670 instrument dates, zero matched-start crossing differences. GBPAUD, USDJPY and XAGUSD revised December 9 highs and closes. Eight fully ready, six invalid quotes, eleven blocked FX checks and three revision holds. Future ticks observed separately.
- 428 full tests passed with two dependency warnings. 55 targeted passed and 294 corruption cases detected. Retained 3C.4 database independently verified with zero daily discrepancy. See MT5_MARKET_DATA_AUDIT.md and results/paper_trading_3d. No activation or 3E work.

## 3D.1 checkpoint - clock and revision investigation
- Windows Time stopped, host behind time.windows.com by 2.625 to 2.630 seconds on December 28. No system changes. December 29 live sample over 180 seconds included 1036 observations, 705 initially future, maximum 2765.2 ms. Original source timestamps retained privately.
- Original cache untouched. Two private independent downloads init-v1 and init-v2 matched on all 28 histories including the three disputed December 9 changes and 14 subsequent sessions. No eligible crossing or latest regime changes. Approval pending. Working readiness checks use separate copy.
- Bounded wait, contract grid, session witness and separate conversion checks under test. Do not start 3E.

## 3D.1 checkpoint - second broker date
- Detected delayed D1 rollover and a new CADJPY December 28 close and spread revision. Added rollover guard. All 35 targeted MT5 tests passed after validating the supported ten-point gold tick grid.
- Fresh init-v3 and independent init-v4 confirmed all four candidate rows, no regime or eligible crossing changes and 15 subsequent sessions for December 9. No operator approvals applied. Final stability run in check-v3 and full pytest underway.

## 3D.1 final live checks
- Three read-only terminal connections each yielded 24 stable READY. All 28 quote, FX, contract, D1 and indicator checks passed. GBPAUD, USDJPY, XAGUSD and CADJPY await explicit approval. No system clock changes. All 294 corruption cases detected. Full test completion pending.

## 3D.1 verification complete
- Engineering PASS. Terminal readiness BLOCKED at 24/28 pending four approvals. 443 full tests passed, no skips or failures, two dependency warnings. Targeted MT5 checks 35 passed. A separate production-path cold-cache probe rejected a missing Friday, passed with the actual session supplied and rejected the omission on refresh.
- See MT5_READINESS_RESOLUTION.md and results/paper_trading_3d1. Do not start 3E.

## 3E prerequisite - 27/28 stable
- Approved GBPAUD, USDJPY and XAGUSD on a new private online copy after verifying original v3 decisions, matching fresh histories, recorded revisions, and zero regime/crossing changes. Existing files preserved. CADJPY has zero subsequent completed sessions and remains blocked.
- Three real terminal checks each returned 27 READY. Windows Time stopped with host about 2.88 seconds behind. Disputed FX sources now block conversion. No account created from live observations.

## 3E checkpoint - synthetic consumer and dry-run monitor
- First 18 runtime tests passed. Completed D1 sessions and an outstanding opening journal are verified separately. 70 sessions on 28 synthetic instruments exercised both sides, a flip, restart, duplicate delivery and backup/restore. Actual MT5 monitor dry run connected with 27 ready and no trading account access.
- Remaining work includes final safeguards, replay evidence and full regression suite. PAPER_ACTIVE unavailable.

## 3E checkpoint - 26 targeted runtime tests passed
- Added overdue liquidation on reconnect, original due-time evidence and missed flip handling. Forced termination after opening commit and duplicate delivery reconciled. Full regression still running.

## 3E - 29 December 2026 - inactive runtime verified, operations blocked
- Full suite 469 passed in 913.25 seconds with two plugin deprecation warnings, including 26 runtime cases. All 294 corruption checks passed.
- Restored synthetic account across 70 sessions and 28 instruments, four parents, one flip, ten fills, no remaining positions. USD 99979.79199888985 ending equity and zero maximum independent discrepancy. Retained historical ledger passed all 15912 daily valuations.
- See results/paper_trading_3e and PAPER_RUNTIME_SAFETY_REPORT.md. Real dry run connected at 27/28. CADJPY requires subsequent confirmation and review. Restore trusted Windows clock synchronization manually. Live financial handoff remains disabled. No observation began. Await separate 3F assignment.

## 3F.1 - isolated terminal checks
- 26, 27, 27 ready across three connections. CADJPY remains under review with latest completed session December 28. NZDCAD recovered after one unavailable reading. Windows Time is stopped. All prior candidates retained. No activation.

## 3F.2 and 3F.3 - journal checkpoint
- Reproduced missed same-opening recovery. Five application tests passed including blocked-to-ready delivery and synthetic broker rollover through the financial consumer with restart. Multi-session outages and mixed same-date openings still require safety review.

## 3F.4 - dashboard
- Chromium at 1920x1080 passed both themes, ten views, exports and a 70-day ledger comparison. Fixed Windows harness cleanup of a held SQLite handle. Browser rerun completed successfully.

## 3F.5 - controls and safety
- Eight targeted tests passed including isolated mock activation, immutable start, pre-start rejection, crossing UTC midnight and no-fill catch-up. No actual prospective account created. Earlier full run passed 472 tests before five additional application cases were collected.

## 3F.6 - deployment
- Installed pinned dependencies using INSTALL.cmd in the dedicated 3.13 venv. pip check passed. Windows Time still stopped and CADJPY still awaiting a subsequent completed observation. Startup verification and final evidence pending.

## 3F.7 - integration checkpoint
- START, CHECK and STOP ran from the Windows deployment. The real read-only console connected on three polls with 26, 23 and 25 valid symbols. No prospective DB. Final poll rejected future EURJPY and GBPUSD ticks. Host behind by about 3.23 seconds and CADJPY still under review.
- Chromium rerun passed 34 checks including independent restore and every daily ledger row. Thirty-five runtime and application tests passed including staggered local opening timestamps. Full rerun underway.

## 3F.7 - hardening checkpoint
- All 37 application and runtime cases passed. Checks include reopening after a held FX observation, no late re-entry, rejected changed history, invalid numeric fields and expired sessions. The initialization gate rechecks all approved cache digests.
- Expanded Chromium checks exposed omitted reversal contribution for no-flip parents. Corrected the reporting and export logic and compared both components with the fills. No account rows changed. Final suite and evidence pending.

## 3F.8 - local Windows release, 29 December 2026
- Engineering PASS for the tested application. Operational BLOCKED. No prospective account or activation. See FINAL_PAPER_TRADING_READINESS.md and results/paper_trading_3f.
- Full pytest 477 passed with two warnings. Final targeted run 37 passed, including three later cases. All 294 corruptions detected and 52 browser checks passed. Zero daily discrepancy over 70 synthetic sessions.
- Installed 3.13 environment recognized the release build. Server stopped after verification. Three console dry-run checks yielded 26, 23 and 25 ready. Restore trusted clock synchronization and confirm CADJPY after a later completed session. Require fresh checks and separate explicit consent before observation.

## 3F.1 checkpoint - opening batches
- Reproduced the later XAUUSD opening returning awaiting successor on ed155e6. The account now commits disjoint batches under a single pending financial date. Independent replay rebuilds each decision before the day closes.
- Fourteen staggered scenarios passed within 51 targeted runtime/application tests. Historical 15912-day verification and the retained 70-day synthetic account passed. An early regression on legacy overdue followups lacked a global bar field. Fixed the verifier to apply that check to opening batches and retain the overdue path.
- Installed console already running. Three observations returned 22, 24 and 19 ready. CADJPY still has no later completed session. Windows Time disabled, NoSync, administrator required. No activation. Full suite underway.

## 3F.1 checkpoint - recovery and operations
- Forced process termination after the later batch committed and before monitor acknowledgment preserved original fills on restart. Exposure cap rejection no longer appears as an execution in dashboard timing. A stale scheduled exit recovering alongside a new metal flip now closes before that flip is processed.
- Restored historical verification from the retained 3C.4 database returned 439 parents, 1204 fills and 15912 daily valuations, USD 112109.61805902966, zero daily discrepancy. 52 synthetic browser checks passed on an isolated port.
- Two fresh CADJPY downloads matched the pending candidate with zero regime/crossing changes and zero subsequent completed sessions. No approval. Median offsets +3.3439421 s and +3.3501804 s on recheck. Windows administrator action required. See FINAL_PAPER_TRADING_READINESS.md.

## 3F.1 final focused validation
- 104 passed including 16 staggered, 26 runtime, 11 application, 35 recovery, 3 state recovery and 13 historical tests. The late liquidation/flip case initially showed momentum before risk reduction. Processing overdue exits before new batches corrected it. All 294 standard corruptions detected.

## 3F.1 release - 29 December 2026
- Full pytest passed 494 tests, two warnings, 880.90 seconds. Final overlapping targeted run passed 104, with 16 staggered cases. Engineering PASS. Operational BLOCKED. Prospective INACTIVE. See results/paper_trading_3f1 and FINAL_PAPER_TRADING_READINESS.md.
- Leave the existing installed console under operator control. Gracefully restart to load the release. Require administrator clock recovery, a later completed CADJPY observation and reviewed approval, then three fresh 28/28 polls and explicit authorization. Never infer authorization from successful tests.

## 3F.2 consecutive sessions — 29 December 2026
- Reproduced the missed EURUSD entry on 9bf0fe9 with and without restart. Both prior assertions that blocked a confirmed local opening now require opening while retaining the daily valuation hold.
- Persisted unvalued date boundaries, local confirmations and strategy deltas separately from later opening batches. The independent verifier uses the latest close available at each decision and checks boundary balances before applying later fills.
- 32 focused tests passed. Four consecutive synthetic sessions with and without restarts matched across all eight polls, zero discrepancy. Independent historical ledger check returned 439 parents, 1204 fills, 15912 daily rows and zero daily error. Full regression and release checks in progress.
- Connected polls 20/28, 26/28, 22/28. NoSync, disabled and stopped, median +3.353394 seconds. CADJPY still awaits a later completed session. Keep observation inactive.

## 3F.2 overnight boundary follow-up
- Reproduced a stale journal read when an overdue EURUSD liquidation committed just before another symbol rolled. The independent verifier rejected the boundary cash mismatch. Reloading the committed journal preserved the exit and the next valuation through restart.
- Full suite 509 passed in 1029.42 s with two dependency deprecation warnings. After collection, added four more regression cases and the overdue-exit fix. Final overlapping runtime, application and staggered run passed 70 in 266.17 s including 33 staggered cases. 513 distinct pytest cases overall. Browser 52 passed and all 294 corruption cases passed.
- Fresh portfolio demo and restart confirmed 5 instruments, 12 completed parents, 26 fills, 860 daily valuations, 240 marks and USD 98493.38390037818 ending equity. Maximum independent component error USD 1.82e-12. No restart discrepancy.

## 3F.2 release check - 30 December 2026
- Installed release fingerprint matched. Engineering PASS, operational BLOCKED, observation INACTIVE. Connected polls 14/28, 14/28, 5/28. Windows Time still stopped and disabled. Median offset +3.604317 s.
- CADJPY December 29 completed. After the first downloads spanned rollover, two expanded retrievals matched the entire pending prefix and successor with zero regime or crossing changes. Explicit operator decision pending. The monitor also flagged 17 newly disputed December 29 candles. No approvals or cache replacements performed.
- See FINAL_PAPER_TRADING_READINESS.md and results/paper_trading_3f2. Require clock recovery, revision reviews and three stable 28/28 polls. Keep the installed console under operator control and require graceful restart to load the repair.

## 3F.3 evidence and acquisition repair - 30 December 2026
- Preserved 24 original, candidate, repeat and working SQLite stores via the SQLite backup API. Integrity checks passed. Private manifest and diagnostic inputs are under the user profile in .qtrading/forensics-3f3.
- All 17 disputed closes and no controls matched the bid vector at 17:53:22.311 UTC on December 29. All 17 original OHLC matched intraday prefixes. Fresh D1 and M1 agreed on all 28. Exact terminal versus upstream attribution is unavailable.
- Added durable validation checks with two D1 windows, M1 reconstruction, immutable accepted data, revision quarantine and pre-session quote rejection. Retained legacy tests and ran 75 focused tests successfully. The new guard held 17/17 stale replays and accepted 11/11 controls.
- Private prefix-review-0.sqlite retains the three previous approvals. All 17 new disputes and CADJPY remain pending. No active cache substitution, broker orders, clock edits or prospective activity. Full suite and final evidence in progress.

## 3F.3 verified release - 30 December 2026
- Engineering PASS. Data integrity and operations BLOCKED. Observation INACTIVE. All three release monitor runs returned 10/28. All quotes, contracts and warm-ups passed, 22 decision and mark conversions passed. Windows Time running manual, median +5.7669 ms but leap 3, stratum 0, last resync error 1. No Windows settings changed.
- 551 passed full pytest, two deprecation warnings. Final MT5 checks 75 passed after two additional tests for repeat audits and dispute labels. 553 distinct cases across both runs. 294 corruption cases and 52 browser checks passed. Installed fingerprint verified.
- The repaired reader rejected all 17 reconstructed stale inputs and accepted all 11 controls. Historical 439 parents, 1204 fills, 15912 valuations and zero daily equity discrepancy. AUDNZD trend class changed but no qualifying signal changed. No changes to trading parameters.
- Open items are Windows synchronization, 18 operator reviews, actual next-rollover evidence and three stable 28/28 observations. The private recorder was exercised once per smoke test only. See MT5_REVISION_OPERATIONAL_GUIDE.md. No activation, startup registration or orders.

## 3F.4 diagnostic checkpoint
94cf063 matches remote. W32Time stopped manual after restart. No console listener. Running installed Monitor.poll three times in DRY_RUN on online backup under ~/.qtrading/review-3f4. Resume from numbered JSON and SQLite snapshots there, never overwrite. Pending independent comparison, operator review, service synchronization, rollover and operational gates. No activation.
Private review.json and read-only verification completed for 18 changes and 10 controls. No approvals. Three DRY_RUN polls 10/28. Running python -m pytest -q on tests/test_{review_3f4,mt5*,application,paper_runtime,staggered_runtime,paper_recovery,paper_state_recovery}.py with JUnit under TEMP/q3f4.xml. Check active pytest before retry. Pending evidence publication and external gates.

## 3F.4 verified checkpoint | December 30
206 distinct focused passes after temporary storage retry (q3f4-retry.xml and q3f4-binding.xml). Installed build unchanged. All tasks stopped. Private review.json unchanged on recheck. No approved changes. Retain original, candidate and all diagnostic files. Next steps require operator decisions, Windows synchronization, actual rollover and post-promotion gates. Read PAPER_TRADING_OPERATIONAL_ACCEPTANCE.md and MT5_REVISION_RESOLUTION_REPORT.md. Never initialize or activate as part of this review.

## 3F.4 operator recorder running | December 30, 2026
Operator started validation at 12:18 PKT. Do not restart, duplicate or connect another MT5 reader while it runs. First three samples connected, 28 prior candles finalized. Clock gate passed on recheck but stale Windows resync error needs follow-up. Read PAPER_TRADING_OPERATIONAL_ACCEPTANCE.md and PAPER_MONITORING_CHECKLIST.md. Synthetic decision overlay only, 27/28 partial, three offline 28/28, injected dispute 25/28. 80 focused tests, 52 browser checks, synthetic 70 days and zero error. No production approvals or prospective account. Next verify genuine rollover before proceeding to individual review.

## 3F.4 pre-overnight checkpoint
Operator intentionally closed the recorder. Do not restart it. Baseline aa1339e. Running python -m pytest -q -k "not test_isolated_activation and not test_initialization" with JUnit at TEMP/q-prep-3f4.xml. Avoid duplicate runs. Pending offline analyzer and fixture tests, installed browser rehearsal, documentation and private review recheck. No activation or promotion.

## 3F.4 offline validation checkpoint
Recorder remains closed. New offline analyzer executed on retained 12-sample file. Four timestamp-boundary failures fixed, then 30 focused cases passed under TEMP/q-prep-extra.xml. New 70-session lab with EURCHF, gold and silver produced 18 fills, 3 flips, 6 parents, zero error. Installed lab browser passed 52 checks. Review evidence unchanged, offline overlay passed 28/28 three times. No real approval. Inspect running suite before restarting, private aggregate evidence under ~/.qtrading/prep-3f4. Still need final suite summary, documentation, staging and remote verification.

## 3F.4 pre-overnight preparation verified | December 30
f8c1115 adds ANALYZE_MT5_ROLLOVER.cmd and 30 offline regressions. Repository run 574 passed, 2 prospective-mode tests deselected, plus 30 distinct new passes. No production fingerprint change. Installed lab 52 browser checks, 70 synthetic days and zero independent error. Latest clock function passed but Windows last resync error 2 remains an independent hold. Rechecked private manifest and all 18 pending bindings. No approvals, cutover, initialization of a prospective account or activation. Daytime recorder intentionally closed. See PAPER_TRADING_OPERATOR_MANUAL.md, PAPER_TRADING_REHEARSAL_REPORT.md, PAPER_TRADING_MONITORING_PLAN.md and PAPER_TRADING_PRE_ACTIVATION_CHECKLIST.md. Operator starts tonight's recorder manually. Next analyze the finished real capture, repeat evidence checks, obtain individual decisions and verify operational gates. Stop before activation.

## 3F.4 overnight investigation checkpoint | December 31
Preserved the overnight capture and verified isolated copies. Four failing
fixtures reproduced cross-session attribution and volume-only misses. The
repaired analyzer preserved the nine December 30 disputes and the GBPCHF
finding. Replaying two separate downloads detected all ten without duplicates.
Both windows pinpointed the same minute for all ten using the original M1
fingerprints. See MT5_OVERNIGHT_FORENSICS.md. 18 earlier reviews still
match, none approved. Three connected polls each returned 10/28, with
three further symbols under separate recorder review. Keep observation inactive.
Completed full pytest with 613 passed and two plugin deprecation warnings.
112 focused, 294 corruption and 52 browser checks passed. The verified
release fingerprint and sanitized counts are in results/paper_trading_3f4_overnight.
Next step is individual operator review. Do not promote a dataset or activate.

## 3F.5 review checkpoint | 31 December 2026

28 individual private packages in review-3f5/decisions-for-review. No operator
approvals. Both download windows corroborated 58,744 rows and all 28 dated
tick summaries agreed on OHLC and minimum spread. An in-memory rehearsal
reached three 28/28 observations and passed eligibility. The isolated lab
ledger independently reconciled. Original console feed unchanged. The first
unapproved dry series has a long gap and cannot count for readiness.
The complete baseline suite passed 613 cases including 294 corruption cases.
The additional 23 isolated checks passed independently. Six financial probes
reconciled with zero maximum discrepancy. The terminal journal exposed
disconnects between polls. The 04:14 UTC minute alerts on two symbols
predicted the only two subsequent changes among 7,280 matched minutes.
Completed D1 history remained stable. Latest actual clone checks returned
10/28 three times with an unsynchronized Windows clock. No activation.
See MT5_REVISION_MANAGEMENT_3F5.md and results/paper_trading_3f5.
Stop at individual operator decisions. Keep the six-field volume witness
separate from the strategy digest. No production policy was changed.

### 3F.5 remediation checkpoint
Private evidence remains under review-3f5/remediation. Two fresh histories,
the four-day M1 holdout and three disposable monitor runs are complete.
No genuine receipt issued. Clock error 2 returned. Resume with the isolated
receipt rehearsal, test XML and final release checks. Never publish a lab cache.

### 3F.5 remediation verification
Receipt, reconnect and stale-clock guards tested. The 636-case suite plus
184 focused cases including 30 new tests all passed, as did 52 browser
checks. Fresh post-wake completed histories matched. The independent lab
verifier found zero error at USD 100,000 with no open positions. No real
decision or account was created. See MT5_OPERATIONAL_REMEDIATION_3F5.md
and results/paper_trading_3f5_remediation for handoff. Await operator
review and clock recovery. Keep genuine readiness blocked.

### 3F.5 operator approval checkpoint, 2026-12-31
Installed release and production clock passed at 20:51 PKT. Peer 0x8, leap 0,
stratum 5, error 0, last successful sync 20:40:21. Pinned manifest unchanged.
Two fresh 28-symbol D1 windows and all 28 individual bindings matched.
The disputed sessions covered 39,986 minutes and 1,170,600 ticks.
No further completed session was available. A separate Dec 31 intraday
XAUUSD discrepancy remains outside the 28 packages (12:00 UTC, 377 M1
volume vs 376 bid ticks twice). Initial M1 lag on 27 symbols cleared on
refresh through 15:50 UTC. Keep live holds separate from these decisions.
Private evidence under review-3f5/remediation/operator-clock-check.
REVIEW_PAPER_CORRECTIONS.cmd cancelled before any consent in a real console.
0 receipts, 28 unresolved. 85 focused tests passed, including LAB resume.
Full regression passed 675 tests with two dependency warnings. At 21:14
the clock gate passed again, last successful synchronization 20:57:09 PKT.
The XAUUSD intraday volume difference persisted on a further retrieval.
No promotion, real approval, prospective account or activation.

### 3F.5 optional grouped consent
REVIEW_ALL_CORRECTIONS.cmd starts empty. The original launcher remains
available. Groups cover only selected pinned inventory members. Each
individual receipt retains its full evidence and signed group digest.
No promotion or activation. Actual launcher cancelled at empty selection
after verifying all 28 packages. No real receipts created. Focused LAB and
review tests passed 108/108 including atomic failure, restart, editing,
selection and compact console display. On January 1 the pinned inventory
check verified the existing individual CADJPY December 28 receipt, leaving
27 pending. The new launcher issued no real receipts. An isolated test
verified that selecting 1-28 preserves that earlier individual receipt.
Full run spanning the overnight interruption had 692 passes and three
fixture setup errors in test_paper_account_verifier. The two interrupted
ledgers matched with zero discrepancy. A clean rerun of that entire module
passed all four tests including 294 corruption cases. XML comparison
confirmed coverage of every setup error. No single uninterrupted full-suite
pass is claimed. No market history was promoted or account activated.

### 3F.6 promotion checkpoint, January 1
Private promotion-3f6 contains integrity-checked original.sqlite (pre-promotion
console feed), prior, stage, receipt-copy and approved.sqlite snapshots with
SHA-256 sidecars. No keys in the workspace. All 28 signatures and the group
binding verified. Two matching completed D1 downloads. Three pre-publication
production polls against the working copy returned 0 ready during the
published closure. Rollback on an isolated clone restored the original
logical dump. The approved snapshot has 58,744 rows through December 30
only and no unresolved reconnect conflict. Preserve these files.
Full suite output in TEMP/3f6-suite.xml. Focused final tests 214 passed.
Before any retry verify whether the installed feed already has all
28 receipt links. Never republish over a changed feed. No authorization
for account creation or activation.

### 3F.6 published and verified
The operational feed was replaced atomically and verified on reopen and
after a graceful installed console shutdown. Do not repeat promotion.
All 28 receipts and 58,744 bars verified with zero reconnect conflicts.
698 full suite passes plus focused final coverage (711 distinct tests),
294 corruption cases and 52 browser checks. Three connected holiday
samples were 0/28. Clock samples passed, failed, passed. Final recheck
passed. Wait for genuine successor, valid quotes, FX and stable clock
and require three eligible active-market observations. No account exists.
See INITIALIZATION_PROMOTION_3F6.md and results/paper_trading_3f6.

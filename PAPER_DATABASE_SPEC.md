# PAPER_DATABASE_SPEC (3C.1)

## Scope
Assignment 3C.1 only: SQLite foundation + durable fill/order/incident persistence primitives + Strategy C fill-safety fixes.
Not included (blocked by 3C.1 stop condition): full portfolio account, historical portfolio replay into SQLite, independent account verifier, MT5 integration, dashboard, launchers, prospective observation.

## Files
- src/qtrading/paper/database.py - connection/open/init/transaction/migration/lock/incident/fill primitives
- src/qtrading/paper/migrations.py - versioned schema migrations (SCHEMA_VERSION=1)
- src/qtrading/paper/strategy_c.py - fill validation/idempotency fixes + incident recording

## Database
- Engine: Python stdlib sqlite3
- Path handling: pathlib.Path (Windows-safe)
- Journal mode: WAL for file DBs
- Durability: PRAGMA synchronous=FULL
- FK enforcement: PRAGMA foreign_keys=ON on every connection
- Busy timeout: PRAGMA busy_timeout=5000 (+ sqlite connect timeout)
- Transactions: explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK via transaction(conn)

## Schema versioning / migrations
- schema_migrations(version PRIMARY KEY, name, applied_at_utc)
- db_metadata stores environment, created_at_utc, schema_version
- apply_migrations(conn) applies pending versions in order inside transactions
- Migration statements execute inside transaction (no executescript auto-commit)
- Failed migration raises and rolls back its transaction (no partial schema version record)

## Tables (v1)
db_metadata, schema_migrations, account_runs, account_config, instruments, market_observations, signals, strategy_states, parent_trades, pending_actions, orders, fills, positions, cash_ledger, fx_observations, position_marks, daily_equity, accounting_incidents, processed_events, reconciliation_results, application_heartbeats, writer_locks

Consolidation note: pending_actions/orders/fills kept separate (action intent vs order vs confirmed execution). Portfolio/accounting tables exist for forward 3C.2+ schema stability but are not populated by 3C.1.

## Key constraints / indexes
- account_runs.account_run_id PRIMARY KEY
- instruments(account_run_id,symbol) PRIMARY KEY; FKs scope child rows to same account+instrument
- orders(account_run_id,order_id) PRIMARY KEY; FK to account_runs/instruments; status/side/qty checks
- fills UNIQUE canonical identity: (account_run_id, symbol, parent_id, order_id, fill_id)
- one confirmed fill per simulated order enforced in DB logic (full-fill-only model) and by order status transition
- indexes on orders status, fills order/symbol-bar, market observations/signal lookups, incidents, cash ledger
- financial checks: positive/nonzero/finite constraints on prices/qty/multipliers where applicable

## Environment / account isolation
- Environments: SYNTHETIC_TEST, HISTORICAL_REPLAY, PROSPECTIVE_PAPER
- DB stores environment in db_metadata; opening/init with incompatible environment raises
- account_runs is unique by account_run_id; cross-account references blocked by composite FKs
- No prospective account activation/start in 3C.1

## Single-writer protection
- writer_locks(account_run_id PK, owner, acquired_at_utc, heartbeat_utc)
- acquire_writer_lock takes lock in BEGIN IMMEDIATE transaction; active non-stale lock by different owner raises
- refresh_writer_lock updates heartbeat for owner
- release_writer_lock removes owned lock
- recover_stale_writer_lock removes stale lock after TTL (unexpected termination recovery path)

## Durable fill/order/incident primitives
- stage_order(...) inserts pending simulated order
- record_fill(...) validates and durably records confirmed fill:
  - identical identity+payload => duplicate no-op
  - conflicting identity payload => rejected + incident
  - unknown order => rejected + incident
  - rejected order => rejected + incident
  - completed order/new fill ID => rejected + incident
  - symbol/side/qty/parent mismatch => rejected + incident
  - invalid/nonfinite/nonpositive price or invalid qty => rejected (ValueError) and not inserted
  - valid pending order => fill inserted and order marked CONFIRMED atomically
- record_processed_event(...) unique (account_run_id,event_identity) for restart-safe dedupe
- record_incident(...) persists incident details (timestamp, account run, event identity, instrument, order/fill IDs, category, expected/received JSON, resolution status)

## Strategy C fill-safety fixes (3C.1)
- on_fill and _confirm_sim_fill share canonical identity/payload validation
- identical confirmed fill: duplicate no-op
- conflicting payload for existing identity: rejected + incident (no mutation)
- unknown/rejected/completed-order confirmations: rejected + incident (no mutation)
- symbol/parent/direction/quantity/price/bar/fill-id validation enforced
- interrupted flip recovery: if close confirmed but momentum not, resumes momentum once (no double-close/duplicate momentum)

## Tests
- tests/test_paper_database.py
- tests/test_paper_fill_persistence.py
- tests/test_paper_3c1.py (strengthened exact interrupted-flip recovery + synthetic fixture)
- tests/test_paper_3b1_repairs.py (deterministic rejected-entry fixture retained)

## Remaining 3C limitations
- No persistent portfolio USD account/P&L/valuation engine yet (3C.2)
- No independent account verifier (3C.3)
- No historical portfolio replay into SQLite (3C.4)
- No subprocess crash-recovery checkpoints/backup automation (3C.5)
- No MT5/dashboard/launchers/prospective observation

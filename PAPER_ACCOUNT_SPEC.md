# Paper account specification through 3C.3

## Scope
The SQLite account simulates a USD portfolio under the frozen Strategy C protocol. Assignment 3C.3 adds a standalone verifier for completed, audited synthetic sessions.
Historical replay, broker connectivity, runtime operation, backup, a dashboard and prospective activation remain outside this milestone.

## Modules
- `src/qtrading/paper/account.py` — `PortfolioAccount` (authoritative USD cash/positions/sleeves, DB persistence, atomic fill application, daily valuation recording)
- `src/qtrading/paper/valuation.py` — FX resolution (identity/direct/inverse), decision/mark modes, previous-available causal FX, mark-to-market helpers
- `src/qtrading/paper/order_manager.py` — deterministic account-wide order IDs (`{symbol}|{local_order_id}`), local ID preservation
- `src/qtrading/paper/portfolio.py` / `ledger.py` — facades

## Accounting schema introduced in v2
- Extends v1 with accounting columns on `orders/fills/cash_ledger/positions/parent_trades` (local IDs, execution ts, fees/multiplier/FX/realized/cash/equity snapshots).
- Enforces one confirmed fill per order at DB level (`ux_fills_one_per_order` on `(account_run_id, order_id)`).
- `record_fill` is savepoint-aware (supports outer atomic transaction); authoritative fields are validated/compared; payload JSON is audit metadata only.
- Missing parent identity rejected when staged order has a parent.
- Conflicting authoritative financial fields rejected even if optional payload JSON unchanged.

## Accounting
- Signed quantity: long +, short -.
- Realized quote PnL = signed_closed_quantity * (exit_price - entry_price) * contract_multiplier.
- Realized USD PnL = realized_quote_pnl * quote_to_usd_rate.
- Cash after = cash_before + realized_usd_pnl - fees_usd (no full notional deduction).
- Unrealized USD = signed_qty * (liquidation_mark - avg_entry) * multiplier * quote_to_usd_rate.
- Equity = cash + sum(unrealized_usd).
- Gross exposure = sum(abs(qty * mark * multiplier * fx)).
- Long mark = bid, short mark = ask.
- Decision-time FX uses previous available close (causal); mark mode can use same-date close for EOD valuation.

## Order/strategy integration
- Strategy C remains decision engine; portfolio account is authoritative for USD balances/position sizes.
- Account-wide deterministic order IDs prevent cross-instrument collisions; local IDs preserved for audit/parity.
- Fill application is atomic (fill + order status + position + cash ledger + processed event + account state in one outer transaction).

## Session evidence in v4

Migration 3 added typed FX, mark and parent columns. Migration 4 creates
`session_inputs` with a foreign key to the account run, one row per trading
date and a unique bar index per run. Existing balances and transactions are
untouched. Migration does not invent historical observations. A legacy run
without raw evidence returns UNVERIFIABLE even after its schema is upgraded.

The audited caller captures `PortfolioCoordinator.session_inputs` after the
session opens and before executing anything. This snapshot contains the
original opening quotes and observation times, decision marks, source FX
observations and the ordered strategy intents, including rejected allocations.
It contains no calculated balances. After the completed bar, the caller adds
the closing bid and ask, FX close series values, session index and close time.
The account writes the input record, SHA-256 checksum, daily valuation, marks
and account state in the same SQLite transaction. The checksum detects
accidental changes. It does not authenticate the source. The synthetic driver
uses the preceding completed close at 23:59:59 UTC and the current open at
00:00:00 UTC. The first session has no prior mark and cannot open a position.

The v4 audit path is explicit. Low-level account callers that do not supply
session evidence cannot receive a clean independent verification. The initial
registration of XAUUSD now records its existing 100-unit contract size.
No previously registered contracts are rewritten.

## Coordinator acceptance and retry

For existing positions every supplied `mark_ts`, `instrument_obs_ts` and
`observation_ts` must be nonblank, parseable and represent the same instant
in UTC. At least one is required. The coordinator rejects future marks and
marks older than the configured maximum age. Valid liquidations run first.
On incomplete valuation only the blocked opening delivery loses its duplicate
key. Its canonical strategy intent remains durable. Calling `on_open` again
with the same event followed by `process_pending` can now execute the intent.
A queued duplicate cannot add another action. Successful execution consumes
the intent atomically with accounting. Terminal cap rejections stay terminal.

## Independent verification contract

Run `python scripts/check_paper_account.py --db PATH --account-run-id run1 --output-dir DIR`.
The verifier uses only the Python standard library. It opens an existing
SQLite file with URI mode=ro and query_only, then reads a consistent snapshot.
Output files go to the requested directory. Exit codes are 0 for verified
replay, 1 for inconsistency or an unreadable database, and 2 for missing
audit evidence. The verifier stops at the first discrepancy. An incomplete
or failed run never certifies any remaining checks.

1. Run SQLite integrity and foreign-key checks, scope records by run ID,
   require unique logical keys, and consume each expected row exactly once.
   Unconsumed records fail verification. Cross-check the initial USD 100,000
   against the frozen protocol.
2. Validate quote sides and UTC causality. Check decision inputs against the
   preceding close. Derive FX independently from source currency pairs using
   USD identity, direct price or reciprocal price. Require matching provenance
   in typed fields and JSON. USD identity needs no external price.
3. Execute recorded intents in liquidation, momentum and fresh-entry order.
   Confirm the prior completed signal against strategy history. Scheduled
   exit occurs 20 bars after entry. Validate parent identity, direction,
   flip timing, shared-open re-entry and both sleeve legs. Legacy nullable
   signal and schedule columns remain null. Timing is checked using actual
   signal history, session index and the original entry.
4. After closes, compute common decision equity from simulated cash and
   prior-close liquidation marks. Deduct gross exposure from equity to obtain
   remaining capacity. Each fresh entry requests one twenty-eighth of equity.
   Momentum requests original allocation plus realized reversal P&L. Cap
   sequentially, check rejection incidents and divide accepted notional by
   execution price, multiplier and FX. Validate buy at ask and sell at bid.
5. Rebuild signed positions, realized USD P&L, embedded spread, explicit
   simulated fees, cash, post-fill equity, order confirmations and event IDs.
   Use the executing quote for that instrument and decision marks for others.
   Explicit fees booked by this protocol are zero. Actual commission,
   financing and swap schedules remain UNKNOWN.
6. Independently mark every open position daily, including no-fill days.
   Net exposure is the signed sum of liquidation notionals. Gross exposure
   sums absolute notionals. Track running peak from initial capital,
   drawdown as peak minus equity and maximum drawdown. Compare persisted
   positions, parent payloads, strategy state and account totals at the end.

The monetary tolerance is USD 0.000001. Quantities, rates and prices use
absolute tolerance 1e-12. Identities and timestamp strings in the output
ledger must match the canonical representations. The restart comparison
checks all deterministic columns across the run-scoped accounting and audit
tables, including JSON payloads. It excludes wall-clock creation, update and
confirmation stamps while retaining daily valuation and execution times.

## Boundaries

The input contract covers completed synthetic D1 sessions with a shared
bar index and current-day close marks. The independent verifier does not
recompute strategy indicators, certify the authenticity of market prices,
or prove that a coordinated rewrite of all evidence never occurred. It
does not certify legacy, partial-session or unaudited histories. Global
writer locks, heartbeats, reconciliation output and administrative metadata
are outside financial equivalence.

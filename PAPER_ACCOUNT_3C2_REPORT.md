# PAPER_ACCOUNT_3C2_REPORT

## Baseline / scope
- Baseline: `d6f776f68f1ebf1e5ee0c4c7dbc825ebdfe26666` (3C.1 complete)
- Scope completed: 3C.2 foundation/fixes + persistent USD account core (no 3C.3+)

## Integration risk fixes
1. **Account-wide order identity (fixed)**
   - Added deterministic account-wide ID: `account_order_id(symbol, local_order_id) = "{symbol}|{local_order_id}"`.
   - Local order IDs preserved for parity/audit (`local_order_id` stored/passed through).
   - Regression: `tests/test_paper_account_3c2.py::test_account_wide_order_identity_no_collision` proves EURUSD/AUDCAD/XAUUSD parent 1 coexist (`EURUSD|P1-E`, `AUDCAD|P1-E`, `XAUUSD|P1-E`) and fill independently.

2. **Authoritative fill comparisons (fixed)**
   - `database.record_fill()` now compares authoritative financial fields (account/symbol/parent/order/fill/bar+execution ts/direction/qty/price/fees/multiplier). Payload JSON is audit metadata only.
   - Identical delivery harmless duplicate; changed financial field rejected even when payload unchanged.
   - Missing parent rejected when staged order has a parent.
   - One-confirmed-fill-per-order enforced at DB level by migration v2 unique index `ux_fills_one_per_order(account_run_id,order_id)`.
   - Tests: `test_authoritative_fill_comparison_ignores_payload_json`, `test_missing_parent_rejected_when_order_has_parent`.

3. **Atomic transactions (fixed)**
   - `transaction()` is savepoint-aware (outer BEGIN IMMEDIATE + nested SAVEPOINTs) to prevent nested BEGIN/implicit commit issues.
   - `PortfolioAccount.apply_fill()` performs reload + fill/order/position/cash-ledger/processed-event/account-state updates inside one outer transaction; failure rolls back.
   - Durable incidents remain recorded as rejected outcomes; invalid financial inserts do not commit as confirmed fills.
   - Test: `test_atomic_outer_transaction_rolls_back`.

## Persistent USD account
- `PortfolioAccount.create/open/close/reload` with SQLite persistence.
- Initial equity $100,000 USD; no reset on reopen.
- Tracks cash, realized P&L, fees, peak equity, max drawdown, positions, sleeves, ledger rows, processed event identities.
- Fill application validates staged order, applies signed-qty accounting, updates avg entry, realized USD P&L, cash (no notional deduction), position, parent/sleeve, cash ledger, processed event, account state atomically.
- Daily valuation/mark recording persists `daily_equity` and `position_marks` (decision/mark FX support in valuation module).

## Evidence (synthetic)
- `results/paper_trading_3c2/synthetic_demo_summary.json` (deterministic open/close/reopen cash+PnL check).
- Key automated evidence: 3C.2 tests + full suite (see final report).

## Limitations / not completed in 3C.2
- Full 28-instrument historical portfolio replay through persistent account not completed.
- Independent account verifier / corruption framework not built (3C.3).
- Full subprocess crash-recovery matrix and backup automation not completed (3C.5).
- StrategyC->portfolio coordinator wiring is partial (core account primitives implemented; full production replay integration remains).
- No MT5/dashboard/launchers/prospective activation.

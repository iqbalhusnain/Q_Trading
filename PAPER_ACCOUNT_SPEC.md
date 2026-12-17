# PAPER_ACCOUNT_SPEC (3C.2)

## Scope
3C.2 only: persistent simulated USD portfolio account/order-management foundation using existing SQLite + Strategy C engine.
Not included: MT5 connectivity, dashboard, independent verification framework, full historical replay, backup automation, prospective activation.

## Modules
- `src/qtrading/paper/account.py` — `PortfolioAccount` (authoritative USD cash/positions/sleeves, DB persistence, atomic fill application, daily valuation recording)
- `src/qtrading/paper/valuation.py` — FX resolution (identity/direct/inverse), decision/mark modes, previous-available causal FX, mark-to-market helpers
- `src/qtrading/paper/order_manager.py` — deterministic account-wide order IDs (`{symbol}|{local_order_id}`), local ID preservation
- `src/qtrading/paper/portfolio.py` / `ledger.py` — facades

## Database (v2 migration)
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

## Known limitations (3C.2)
- Not a full historical portfolio replay/verifier (3C.3/3C.4).
- StrategyCInstrument still emits local-style execution semantics internally; account-wide IDs are enforced in DB/order manager layer.
- End-to-end 28-instrument historical portfolio replay into this account is not completed in 3C.2.
- No backup/restore automation, no MT5, no dashboard.

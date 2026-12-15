# Execution engine specification (Assignment 2A)

## Scope
Reusable single-instrument execution and accounting engine (`src/qtrading/execution/engine.py`),
account currency = quote currency. Strategy integration, portfolio allocation, FX conversion,
walk-forward and statistics belong to later assignments.

## Conventions
- OHLC prices are bid; ask = bid + spread.
- Buys execute at ask + adverse slippage (`slippage_frac * spread`); sells at bid - slippage.
- Margined account: `cash = initial + realized - commissions`; equity is liquidation value
  (longs at bid, shorts at ask). Full notional is not debited.
- Contract multiplier default 1. Gross exposure = |qty| * price * multiplier.
- Identity: equity = initial + realized + unrealized - fees (asserted in tests).
- Embedded spread is inside execution prices; it is never subtracted twice.
- Leverage: |qty| * price * mult <= max_leverage * equity, else ValueError.

## API
- `Order(order_id, symbol, side, quantity, submitted_at, reason)` - validated on construction.
- `ExecutionEngine.submit/cancel/execute/mark/liquidate/state`.
- `Fill` records order id, fill id, timestamp, signed delta, prev/new qty, bid/ask, price,
  spread, slippage, commission, realized P&L, cash and equity after.
- `ChronologicalRunner(engine, on_bar).run(bars)` - decisions at a completed bar, fills at the
  next bar's open, final-bar liquidation.

## Accounting model
Average entry price: additions use the weighted average, partial reductions keep it,
reversals close the old quantity (realizing P&L) and open the remainder at the new price.
Insolvency: when the equity after a fill is <= 0 the account is FAILED - terminal equity is
frozen (no recovery), pending orders are cancelled and all further orders are rejected.

## Known limitations
- Single instrument, quote-currency accounting, simplified margin (no broker liquidation rules).
- Financing/swap is not modeled (no historical swap data).
- The package layout is consolidated into one module to avoid premature abstraction; it can
  be split when strategy integration arrives.

## Rejection, failure and final-bar policy (2A.1)

- Orders execute per order, sorted by ID. Each is removed from pending before the fill is
  attempted; a rejection is recorded in `engine.rejections` (order ID, reason, timestamp)
  and re-raised. Earlier fills of the batch stand, and execute() never duplicates a fill.
- Leverage is checked only when exposure increases (a closing order always executes).
  The proposed post-fill quantity, price, fee, unrealized P&L, equity and notional are
  computed before the account is mutated.
- Insolvency is enforced on every valuation - open marks, close marks and fills. When
  equity <= 0 the account FAILED: terminal equity frozen (never recovers), pending orders
  cancelled, all later submissions rejected. state() keeps equity = cash + unrealized by
  reporting the reconciling unrealized at failure.
- The runner processes each bar as: fills at the open, mark at the close, then the
  callback (skipped once the account has failed). On the final bar pending orders are
  expired with reason `expired_at_end_of_data` and any open position is liquidated once,
  with the deterministic order ID `LIQ-P<position_id>`; a second call is a no-op.

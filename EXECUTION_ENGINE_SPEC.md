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

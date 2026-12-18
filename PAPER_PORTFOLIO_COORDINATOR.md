# Portfolio Coordinator (3C.2B, partial)

## Class
- `src/qtrading/paper/portfolio.py` — `PortfolioCoordinator`

## Public interface
- `PortfolioCoordinator(account: PortfolioAccount, instruments: list[str] | None = None)`
- `add_instrument(symbol) -> StrategyCInstrument`
- `on_completed_bar(symbol, bar) -> dict` (delegates to Strategy C instrument)
- `on_open(symbol, bar) -> dict` (collects pending actions from frozen Strategy C state)
- `process_pending(ts_utc, fx_quotes, market_marks, fx_sources) -> list[dict]`
  - deterministic order: exits/flip_closes, then flip_opens, then fresh entries
  - common equity snapshot for fresh entries (after exits)
  - gross exposure cap applied incrementally
  - stages orders in DB, applies fills to `PortfolioAccount` (authoritative), updates strategy state
- `record_daily_valuation(date, marks, ts_utc=None)`
- `state_snapshot() -> dict`
- `restore()`

## Rules implemented
- $100,000 initial equity, 1/28 fresh allocation, 1.0x gross cap, fractional units, no idle cash interest.
- Fresh size: `target_usd = equity_snapshot/28`; `qty = target_usd/(price*multiplier*quote_to_usd_rate)`.
- Momentum size: `sleeve_usd = original_allocated_usd + realized_reversal_usd - sleeve_costs` (from sleeve/account), capped by remaining exposure.
- Scheduled liquidation processed before fresh shared-open entry in batch ordering.
- Deterministic simultaneous-event ordering (input order independent).

## Limitations
- Not fully wired to StrategyCInstrument internal execution callbacks (coordinator drives account fills and minimal state updates; full StrategyC event-loop integration/refactor still needed).
- Synthetic demo script / full chronological ledger / full acceptance evidence not completed in this session.
- No MT5/dashboard/3C.3.
# PAPER_STRATEGY_ENGINE_SPEC

## Scope
Production Strategy C event-driven engine for Assignment 3B. Historical replay and future prospective trading use the same strategy implementation in `src/qtrading/paper/`.

## Modules
- `src/qtrading/paper/state.py` - serializable per-instrument state (`FLAT, PENDING_ENTRY, REVERSAL, PENDING_FLIP, MOMENTUM, PENDING_EXIT/CLOSED` semantics), pending actions, transition history.
- `src/qtrading/paper/indicators.py` - causal indicator primitives (z-score, ER, vol, causal percentile, tercile, crossing). No lookahead.
- `src/qtrading/paper/strategy_c.py` - `StrategyCInstrument` event-driven engine.
- `src/qtrading/paper/historical_clock.py` - raw historical bar stream adapter (completed bars only).
- `scripts/replay_paper_strategy_c.py` - full 28-symbol replay from raw market data.
- `scripts/check_paper_strategy_c.py` - independent parity checker against verified ledgers.

## Event interface
- `on_bar_close(bar)` - processes a completed bar only; may emit signal/intent for next session open.
- `on_session_open(bar)` - executes due pending actions at session open (scheduled liquidation first, then flip, then entry, then post-exit boundary entry).
- `on_quote(quote)` - routes session-open quotes to `on_session_open`.
- `on_fill(fill)` - fill hook / duplicate protection (engine executes synchronously in replay; adapter hook for prospective).
- `get_state()` / `restore_state(payload)` - JSON-serializable state snapshot/restore.
- `feed_bar(row)` - historical adapter convenience: applies bar open execution then bar close decision in chronological order.

## Causality / lookahead guards
- Decisions at time `t` use only completed bars <= `t`.
- `z` uses close window ending at current completed bar; `z_prev` is prior completed bar.
- ER/vol/terciles use past-only rolling windows and causal percentile (`value > past window values`, min periods 500).
- No future OHLC/spread/regime/quantile/crossing search or holding-period knowledge.
- Incomplete D1 candle cannot be confirmed; only completed bars fed via replay/clock.
- Duplicate/out-of-order event IDs are ignored/rejected.

## State
Per instrument state includes: symbol, state, last processed completed bar/event id, processed event IDs, parent id, original signal bar/timestamp/direction/z, regime classification, entry/scheduled exit bars, actual entry price, qty/side, initial allocated sleeve capital, flip decision/execution bars, post-close sleeve equity, momentum sizing price, remaining holding bars, pending actions, transition history/reasons.

## Frozen Strategy C rules (preserved)
- Signal at completed close `b`, execute next valid session open `b+1`.
- Scheduled liquidation at open `b+21` (20 bars after entry bar).
- Negative extreme -> long reversal; positive extreme -> short reversal.
- Eligible only in strong trend / high volatility regime (ER tercile 2 and vol tercile 2).
- First qualifying same-direction repeat flips only when execution strictly before scheduled liquidation (`repeat_bar + 1 < scheduled_exit_bar`).
- Flip: close reversal first, capture post-close sleeve equity, size momentum from actual post-close equity / momentum-side execution price, retain original parent/scheduled liquidation.
- No second flip after momentum. Crossings during momentum are logged as blocked.
- Never extend holding period.
- Never create another parent while occupied.
- Boundary: signal on `b+20` cannot flip expiring position; scheduled liquidation executes first at `b+21`; qualifying fresh entry from `b+20` may execute same open after flat.
- Unit-capital per parent trade (sleeve) for historical C parity; portfolio layer sizes USD notionals separately.

## Safety
- No broker order submission functions, no `order_send`, no MT5 order placement.
- Strategy decisions are separated from market-data acquisition, accounting, and order execution.

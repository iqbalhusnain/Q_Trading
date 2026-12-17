# PAPER TRADING PROTOCOL V1 (Frozen before prospective observation)

Status: FROZEN for prospective paper observation. Created before collecting any prospective results.
Historical research is complete. No further historical strategy optimization.

## 1. Identity / version

- Repository: `D:\github\Q_Trading` (origin `iqbalhusnain/Q_Trading`)
- Baseline reviewed/corrected commit: `e98f8eaab8b69dbf911984ad29823f9e97aaa1dc`
- Protocol version: `PAPER_TRADING_PROTOCOL_V1`
- Strategy version: `C_v1_frozen` (Strategy C only; A/B archived)
- Frozen execution ledger lineage: `29c8c12` (verified A/B/C execution) + portfolio corrections through `e98f8ea`
- Prospective observation start timestamp: TO BE RECORDED when 3F readiness is PASS and operator explicitly starts prospective mode. No prospective period is started by historical/synthetic tests.

## 2. Frozen strategy definition (NO CHANGES)

Do not optimize or change: signal generation, crossing thresholds, regime classification, indicator parameters, entry conditions, flip conditions, holding periods, instrument universe, portfolio allocation, leverage rules. No ML, no extra filters, no stop-loss/profit-target.

- Universe (28, fixed): AUDCAD, AUDCHF, AUDJPY, AUDNZD, AUDUSD, CADCHF, CADJPY, CHFJPY, EURAUD, EURCHF, EURGBP, EURJPY, EURNZD, EURUSD, GBPAUD, GBPCHF, GBPJPY, GBPNZD, GBPUSD, NZDCAD, NZDCHF, NZDJPY, NZDUSD, USDCAD, USDCHF, USDJPY, XAGUSD, XAUUSD.
- Timeframe: D1 completed bars only.
- Signal: z-score crossing/regime logic exactly as verified implementation (`scripts/strategy_execution.py` / `scripts/mr_alpha.py` / `src/qtrading/execution/engine.py` conventions). Negative extreme => long reversal; positive extreme => short reversal.
- Eligibility: strong-trend/high-volatility confirmation as existing verified rule.
- Timing: signal at completed close `b` executes at next available session open `b+1`. Scheduled liquidation at open `b+21` (20 trading bars held). Count actual instrument trading bars, not calendar days.
- Strategy C flip: first qualifying same-direction repeat triggers flip only when execution occurs before scheduled liquidation; close reversal before opening momentum; size momentum from actual post-close sleeve equity; keep momentum until original scheduled liquidation; ignore additional crossings during momentum; never extend original holding period; boundary at `b+20` preserved (no flip on expiring parent bar); only one active parent per instrument.
- Shared open ordering: scheduled liquidation before fresh same-open entry. Deterministic processing.

## 3. Account / portfolio (frozen)

- Initial account equity: **$100,000 USD** (simulated, independent).
- Account currency: USD.
- Start state: flat simulated account (no historical trades imported into prospective P&L).
- Allocation per fresh entry: 1/28 of account equity at entry decision (common pre-entry equity snapshot after exits for simultaneous entries).
- Maximum gross exposure: 1.0x equity. Gross-exposure cap checks use decision-time valuations only (no same-session close/mark/FX).
- Fractional simulated units: allowed (primary research account). Broker lot feasibility reported diagnostically only; no silent rounding.
- Idle cash interest: 0%.
- Leverage: no leverage above 1.0x gross exposure cap (research account).

## 4. Execution / pricing / FX (causal)

- Read-only MT5 market data only. No broker orders.
- Buy at observed ask; sell at observed bid; close long at bid; close short at ask.
- Next-open orders use first valid executable quote observed at/after new session begins. No retrospective fills.
- Decision-time / sizing / fill FX uses previous available D1 close strictly before fill/decision date (no same-session close). End-of-day mark FX uses same-date D1 close.
- FX source/timestamp/rate/direction/mode recorded per observation. Missing conversion => carry last available and log `fx_carried=true`; impact quantified.
- Spread cost is embedded by bid/ask execution. Do not double-count spread.

## 5. Costs / diagnostics

Primary research account (frozen): observed bid/ask spreads; no invented costs; financing/commissions unknown = recorded UNKNOWN (not zero-confirmed).
Diagnostic view (separate, same decisions): broker commission/swap/financing/slippage assumptions only where reliably available; clearly labeled; never feeds back into signals or primary account.

## 6. Data / reliability policy

- Completed D1 bars only for signals. Current forming D1 candle never used.
- Data freshness checks required; stale/missing/invalid quotes block execution for affected symbol and are logged.
- Missed execution policy: if app offline at scheduled execution, do not fabricate historical fill. Record missed incident with scheduled/actual timestamps and reason. For overdue exits, prioritize closing at first valid observed quote and record delay.
- Restart/recovery: restart-safe, idempotent, no duplicate signals/fills/parents; reconcile after restart; config/strategy-version change detection required.
- Timezones: record broker timestamps and UTC timestamps.

## 7. Recordkeeping / audit

Persist config, strategy version, instrument metadata, completed bars/snapshots needed, signals, regime observations, pending orders, fills, positions, parent trades, portfolio snapshots, daily equity, FX observations, costs, missed executions, incidents, heartbeats, audit events.
Every fill/decision must record: signal timestamp, scheduled execution timestamp, actual execution timestamp, delay, bid, ask, spread, fill price, requested/executed qty, FX rate/source/timestamp, equity before/after, order/fill/parent/position IDs, reason, strategy version.

## 8. Evaluation schedule (reporting only)

- 30 days: operational review
- 90 days: execution/reliability review
- 180 days: preliminary research review
- 365 days: annual research review
- Every 25 completed parent trades: statistical review

No automatic promotion to live trading, no parameter changes, no significance claims from insufficient observations.

## 9. Safety

PAPER TRADING ONLY. No real/demo orders, no `order_send`, no broker-side position modification, no interaction with existing broker positions. System must remain incapable of executing broker orders even if connected to a real MT5 account. Credentials/secrets never committed.

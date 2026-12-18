# Assignment 3C.2A — Persistent Accounting Correctness

Baseline: `6878f30a2a1e71f916fa431528581f28b2f3171d`
Scope: five accounting corrections only (no coordinator, no historical replay, no verifier, no MT5/dashboard/backup/activation).

## Defects verified and corrected

| Defect | Verified | Correction | Evidence |
|---|---|---|---|
| 1. Post-fill equity used `equity_after = cash_after` (ignored unrealized P&L) | Yes (`src/qtrading/paper/account.py` apply_fill) | Post-fill equity now = `cash_after + sum(unrealized_usd_all_open_positions)` using execution-time bid/ask for the filled symbol and provided contemporaneous marks for other open positions; liquidation-side mark used (long->bid, short->ask). If valuation incomplete: risk-increasing fills rejected (`incomplete_valuation`, equity_after=None); risk-reducing fills allowed but store incomplete status (no cash substitution). | `tests/test_paper_account_3c2a.py::test_defect1_post_fill_equity_includes_unrealized_spread`, `::test_defect1_short_direction_equity` |
| 2. `record_daily_valuation()` stored FX source price as `bid` and `ask=None` | Yes | Position marks now persist instrument bid/ask/liquidation mark, qty, avg entry, multiplier, quote currency, quote-to-USD rate, FX source symbol/price/timestamp, instrument observation timestamp, valuation timestamp/purpose, unrealized P&L. FX source price is not substituted for instrument market price. Repeated same valuation event/purpose is deduped before insert. | `tests/test_paper_account_3c2a.py::test_defect2_position_marks_persist_real_bid_ask`, `::test_defect2_marks_eurusd_short_usdjpy_short_xauusd_eurchf_multi_no_fill` |
| 3. `INSERT OR REPLACE` on `parent_trades` overwrote original entry/lifecycle fields | Yes | Lifecycle-aware UPSERT preserves original parent id/symbol/signal/entry bar+ts/direction/allocated/scheduled liquidation; updates reversal/flip/momentum/final exit fields separately; uses execution timestamps for financial events. Schema v3 adds explicit parent lifecycle columns. | `tests/test_paper_account_3c2a.py::test_defect3_parent_trade_preserves_original_entry`, `::test_defect3_lifecycle_A_B_C_D_E_F`, `::test_defect3_D_E_F` |
| 4. Canonical fill comparison excluded FX conversion info | Yes | Authoritative fill identity now includes quote_to_usd_rate, fx_source_symbol/price/ts/direction plus existing financial identity fields; normalized authoritative fields only (payload JSON not authoritative). Future FX observations rejected. Identical redelivery remains harmless duplicate; conflicting FX/financial redelivery rejected and incident recorded. Legacy schema-v2 rows compared by available common keys. | `tests/test_paper_account_3c2a.py::test_defect4_fx_conflict_rejected_and_state_unchanged`, `::test_defect4_future_fx_and_rate_conflict`, existing `tests/test_paper_fill_persistence.py` / `tests/test_paper_account_3c2.py` |
| 5. In-memory account mutated before SQL commit / rollback could leave object inconsistent | Yes (risk from mutation-before-commit pattern) | `apply_fill()` snapshots in-memory state, uses explicit outer `BEGIN IMMEDIATE`/`COMMIT`/`ROLLBACK` (savepoint-safe via DB layer), restores snapshot + reloads on any exception; duplicate/conflicting fills roll back and reload before return. `record_daily_valuation()` also snapshot+rollback+reload guarded. | `tests/test_paper_account_3c2a.py::test_defect5_rollback_keeps_object_consistent_without_manual_reload` |

## Mandatory numerical fixture (Defect 1)
- Starting cash: $100,000
- Long EURUSD 10,000 units, entry ask 1.1002, current bid 1.1000
- Result: cash=$100,000.00, unrealized P&L=-$2.00, equity=$99,998.00 (status=complete)
- Second instrument opened while first has nonzero unrealized P&L (AUDCAD short, bid 0.9000 ask 0.9005, qty 1000, USD/CAD 1.3333333333 => quote_to_usd 0.75): AUDCAD unrealized = -1000*(0.9005-0.9000)*1*0.75 = -$0.375; combined unrealized = -$2.375; equity = $99,997.625. Both positions included.

Evidence: `results/paper_trading_3c2a/evidence_summary.json`.

## Persisted bid/ask verification (Defect 2)
- Position marks store actual instrument bid/ask (not FX source). Example USDJPY: symbol_bid=110.50 symbol_ask=110.60 liquidation_mark=110.50 (long uses bid), fx_source_symbol=USDJPY fx_source_price=110.55 (conversion source, separate). XAUUSD multiplier persisted as 100. EURCHF cross stored USDCHF source + inverse rate.
- Independent recomputation matched stored unrealized within $0.000001 for all tested rows (EURUSD short, USDJPY short, XAUUSD long multiplier, EURCHF cross).
- Repeated same valuation event did not create duplicate rows.

## Parent lifecycle preservation (Defect 3)
- Cases covered: A long entry+exit, B short entry+exit, C long reversal->short momentum->exit, D short reversal->long momentum->exit, E restart between flip legs, F rejected/conflicting momentum opening.
- Original entry bar/timestamp/direction/allocated preserved after exits/flips/restarts/conflicts.

## FX conflict protection (Defect 4)
- Same fill identity with changed FX rate/source rejected (`conflicting_fill_identity`), incident recorded, cash/position/fill count unchanged.
- Future FX observation rejected (no fill inserted, state unchanged).

## Rollback consistency (Defect 5)
- Deterministic trigger failure after cash-ledger insert forced exception during `apply_fill()`.
- Immediately after exception (no manual reload): object cash remained $100,000, no EURUSD position exposure, DB account_state cash $100,000, fills=0, order still PENDING.
- This proves object+DB consistency on rollback for the tested injection point.

## Schema
- Schema v2 preserved/migratable; v3 adds 3C.2A columns (`position_marks` bid/ask/mark/qty/avg/multiplier/quote/fx/valuation fields; `parent_trades` original/lifecycle fields; `fills` fx source fields).

## Final repairs (baseline fd1a362)

Independent reviewer reproduced 4 defects; all fixed and regression-tested.

1. **Missing liquidation quotes incorrectly accepted** (`account.py` `_compute_equity_after`): removed execution-price fallback for missing bid/ask. Missing required quotes now return `incomplete_missing_current_bid_ask`; risk-increasing fills rejected with no financial mutation. Evidence: `results/paper_trading_3c2a/final_evidence.json` (`defect1_missing_quotes`), `tests/test_paper_account_3c2a_final.py::test_defect1_missing_bid_ask_rejected_for_risk_increasing`.
2. **Missing non-USD FX defaulted to 1.0**: non-USD positions now require valid positive quote_to_usd_rate (USD identity only for USD-quoted symbols). Missing FX returns `incomplete_missing_fx_rate` and rejects risk-increasing fills. Exact repro: valid USDJPY+EURUSD with valid FX => equity $99,898.00 / unrealized -$102.00; missing USDJPY FX rejected (no mutation). Evidence: `defect2_missing_fx`, `test_defect2_missing_non_usd_fx_rejected`.
3. **Future intraday FX timestamp accepted**: `record_fill()` now prefers precise `source_ts` (never discards intraday precision), validates against execution timestamp, rejects future/malformed/contradictory timestamps, and records durable `invalid_or_future_fx_timestamp` incident. Repro (execution 2020-01-01T00:00:00Z, source_ts 2020-01-01T19:00:00Z) rejected; no fill inserted; incident persisted. Evidence: `defect3_future_intraday_fx`, `test_defect3_future_intraday_fx_timestamp_rejected`.
4. **Accounting incidents lost during rollback**: `apply_fill()` rolls back financial tx then persists rejection incident durably (deduped) outside rolled-back tx. Conflicting-price repro now leaves incident count=1 after reopen. Also covered conflicting FX rate/source timestamp, unknown order, wrong symbol/parent, completed-order new fill; repeated identical delivery deduped. Evidence: `defect4_incident_persisted_after_rollback`, `test_defect4_incident_persists_after_rollback_conflicting_price`, `test_defect4_incident_persists_unknown_order_wrong_symbol_parent_completed_new_fill`, `test_defect4_conflicting_fx_rate_and_source_timestamp_persist`.

## 8 rollback fault-injection results

| # | Injection point | Failure triggered | Object consistent (no manual reload) | DB consistent / no partial financial records | Reopen identical | Retry applied once |
|---|---|---:|---:|---:|---:|---:|
| 1 | after confirmed-fill insertion | yes | yes | yes (fills/ledger/processed/orders unchanged) | yes | yes |
| 2 | after in-memory position mutation | yes | yes | yes | yes | yes |
| 3 | after in-memory cash mutation | yes | yes | yes | yes | yes |
| 4 | after parent update | yes | yes | yes | yes | yes |
| 5 | after position persistence | yes | yes | yes | yes | yes |
| 6 | after cash-ledger insertion | yes | yes | yes | yes | yes |
| 7 | before final account-state persistence | yes | yes | yes | yes | yes |
| 8 | during daily valuation persistence | yes | yes | yes (state/cash unchanged) | yes | yes (valuation retry) |

Evidence: `tests/test_paper_account_3c2a_final.py` (14 passed).

## Limitations / not done
- No "failed-before" pre-fix artifact captured (fixes implemented in-session); reviewer repros + regression tests are passing-after evidence.
- 3C.2 still incomplete overall (no StrategyC->portfolio coordinator, no 34-case matrix, no full synthetic demo table, no historical replay/verifier/backup automation).
- No MT5, dashboard, backup automation, prospective activation.
- Legacy test fixtures were updated to provide explicit valid bid/ask (production safeguards not weakened).

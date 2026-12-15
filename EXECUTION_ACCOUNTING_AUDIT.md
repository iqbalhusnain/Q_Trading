# Execution accounting audit (Assignment 2A)

## Legacy spread-cost reporting defect (scripts/backtest.py:88)
- Before: `costs += (max(trade, 0) if invest_all else abs(trade)) * s[i]` - in fixed-unit mode
  the spread was charged on both purchases and sales.
- After: `costs += max(trade, 0) * s[i]` - the spread is charged only when buying at the ask.
  Equity paths are unchanged (the variable feeds reporting only).

Fixture (constant price 100, equity 1,000, qty 1, entry spread 1, exit spread 3):
| Case | Equity | Cost before | Cost after |
|---|---|---|---|
| Long (buy 101, sell 100) | 999 | 4 | 1 |
| Short (sell 100, cover 103) | 997 | 4 | 3 |

## Independent reconciliation
- 1,000 deterministic random order sequences, 60 orders each, 60,000 fills.
- Independent cash-flow reference account (tests/reference_accounting.py) does not import
  the production engine.
- Product cash-flow vs margined identity: cash_prod = cash_ref + qty * avg_entry.
- Max equity / cash-identity / realized / quantity / fee discrepancies: all <= 1e-9
  (see results/execution_engine_v1/randomized_reconciliation_summary.csv).
- 0 failed reconciliations.

## Verified invariants
- Long round trip loses one spread at the entry bar; short round trip at the exit bar.
- Reversals record exactly one fill with close and open components.
- Bankruptcy freezes equity; no reopening; no artificial recovery.

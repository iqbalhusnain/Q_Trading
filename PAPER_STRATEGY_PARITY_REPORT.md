# PAPER_STRATEGY_PARITY_REPORT

## Scope
Assignment 3B parity/integration check for production Strategy C paper engine.
Reference ledgers (`results/strategy_execution_v2/c_parents.csv`, `c_fills.csv`) were used only for comparison/verification, never as strategy inputs.

## Independent Replay (raw market data -> engine)
Source: `scripts/replay_paper_strategy_c.py` using `src/qtrading/paper/strategy_c.py`.

Observed totals:
- parents: 439 (expected 439)
- flipped: 163 (expected 163)
- no-flip: 276 (expected 276)
- fills: 1204 (expected 1204)

## Ledger Parity (paper vs verified reference)
- keys match: True
- fill keys match: True
- only paper/ref keys: 0/0
- only paper/ref fills: 0/0
- exact field checks: {
  "entry_bar_exact": true,
  "scheduled_exit_bar_exact": true,
  "exit_bar_exact": true,
  "initial_side_exact": true,
  "flipped_exact": true,
  "max_return_diff_pp": 0.0,
  "return_within_1e-8pp": true,
  "flipped_repeat_bar_exact": true,
  "flipped_flip_execution_bar_exact": true,
  "flipped_post_close_equity_max_abs_diff": 0.0,
  "flipped_momentum_sizing_price_max_abs_diff": 0.0
}
- max parent return diff: 0.0 percentage points (tolerance <= 1e-8 pp)
- fill numeric max abs diffs: {
  "qty_max_abs_diff": 0.0,
  "price_max_abs_diff": 0.0,
  "equity_after_max_abs_diff": 0.0,
  "cash_after_max_abs_diff": 0.0
}

## USD Portfolio Integration (newly generated fills -> verified replay)
Source: `scripts/portfolio_replay_2c.py` replay logic applied to newly generated paper fills (`results/paper_trading_3b/paper_c_fills.csv`) with verified C parents.

- fill rows processed: 1204
- skipped fills: 0
- days compared: 15912
- ending equity (reference): 112109.61805902964
- ending equity (new fills): 112109.61805902963
- max abs diff equity USD: 1.4551915228366852e-11
- max abs diff cash USD: 1.4551915228366852e-11
- max abs diff gross USD: 7.275957614183426e-12
- max abs diff unrealized USD: 1.1368683772161603e-13
- daily equity path reconciled: True

Note: the ~1e-11 USD max difference is floating-point serialization/aggregation noise; no logical mismatch.

## Result
PASS - production engine reproduces Strategy C historical behavior and USD portfolio integration reconciles on daily equity path.

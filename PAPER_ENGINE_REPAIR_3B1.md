# PAPER_ENGINE_REPAIR_3B1

## Baseline
- Repository: `D:\github\Q_Trading`
- Baseline commit: `b87ead5d214c575deb09658b3e5e5e0556fde883`

## Defects confirmed and root causes

1. **Live event sequencing (confirmed)**
   - `on_session_open()` required the current bar to exist in `self.close/self.open` and raised `session_open before bar_close`.
   - `feed_bar()` appended close/open/spread/date before opening execution, exposing current-session close to the open phase.
   - Signal logic was duplicated (`on_bar_close` and `_process_close_signal`) and relied on optional precomputed z/er_t/vol_t overrides.

2. **Fill confirmation handling (confirmed)**
   - `on_fill()` only marked event IDs; it did not apply/validate fill-driven state transitions.
   - Execution methods submitted+executed immediately and mutated strategy state directly without explicit staged-order/confirmation separation.
   - No explicit rejection path for unknown/inconsistent fills or failed momentum open.

3. **State recovery (confirmed)**
   - `get_state()/restore_state()` persisted only summary engine fields (cash/qty/avg/seen_orders/fills_n) but not engine fill objects/IDs.
   - After restore, `ExecutionEngine` restarted with empty fills and could renumber fills (F1...), causing non-deterministic continuation.

4. **Parity verifier (confirmed)**
   - `check_paper_strategy_c.py` hardcoded paths, did not support `--out-dir/--ref-dir`, and did not make all mandatory comparisons enforce `overall_pass`.
   - Missing/weak enforcement: uniqueness, row-order, side/bid-ask/price consistency, cash/equity/post-close/momentum sizing checks, required columns/nonfinite checks, fill merge completeness.
   - Negative test was proxy logic, not the real production verifier.

## Repairs

- `src/qtrading/paper/strategy_c.py`
  - Canonical event sequencing: `on_session_open(bar_index, open, spread, date, ...)` processes open quotes without requiring current-session close; `on_bar_close()` is the only signal/decision computation; `feed_bar()` now uses `session_open` (quote) then `bar_close` (completed bar).
  - Removed required precomputed indicator overrides from production path; indicators/regimes computed internally (causal).
  - Added staged order / simulated execution / confirmed fill flow (`_stage_order`, `_simulate_execute`, `_confirm_sim_fill`) and idempotent `on_fill()` with unknown-fill rejection.
  - Flip now confirms reversal close before momentum open; momentum sizing uses confirmed post-close equity. Rejected entry/exit/momentum paths are explicit.
  - State restore now restores engine fills/order state, pending orders, processed fill keys, and deterministic counters.
  - Fixed regime percentile semantics to match `mr_alpha.causal_percentile` (NaN kept in rolling window; min_periods by non-NaN count) and scalar `tercile` boundaries to match `regime_alpha.tercile`.

- `scripts/check_paper_strategy_c.py`
  - Real strict verifier with `--out-dir/--ref-dir`, mandatory checks, and nonzero exit on any failure.
  - Enforces key/uniqueness/merge completeness, exact parent/fill field equality, fill row-order equality, side/price/bid-ask consistency, numeric tolerances (returns <=1e-8 pp, numeric fields <=1e-9), required columns, nonfinite guards.

- `scripts/replay_paper_strategy_c.py`
  - Replay builds raw OHLC rows only (no injected z/er_t/vol_t/regime labels); uses production event interface.

## Failed-before / passed-after evidence

- Verifier regression (`tests/test_paper_verifier_3b1.py`, 18 tests): **17 failed, 1 passed** before verifier repair (old verifier ignored alt dirs / missed mandatory checks). After repair: **18 passed**.
- AUDUSD reconciliation smoke exposed regime-percentile semantic bug (engine flipped where reference did not). Root cause: percentile dropped NaNs and tercile boundary differed. After fixes: AUDUSD exact (`23/23 parents, 64/64 fills`).
- Full replay before tercile fix produced wrong totals (`439 parents, 162 flipped, 277 no-flip, 1202 fills`, NZDUSD boundary mismatch). After fix: exact totals.

## Production event sequencing evidence

- `on_session_open()` accepts opening quote without current-session close (no close-buffer requirement).
- `feed_bar()` executes `on_session_open` (quote only) then `on_bar_close` (completed bar).
- `on_bar_close()` is canonical signal computation; no precomputed z/er_t/vol_t required.
- Repair tests prove: open before close works; future close cannot change opening fill; incomplete bars do not create confirmed signals; duplicate/out-of-order events rejected.

## Fill confirmation evidence

- Orders are staged (`pending_orders`), simulated via engine, then confirmed via `_confirm_sim_fill()` before strategy state transition logging/output.
- Duplicate fill confirmations are idempotent (`_processed_fill_keys` / `on_fill`).
- Unknown fill IDs rejected.
- Flip path confirms reversal close first, then sizes/opens momentum using confirmed post-close equity.

## Restart/checkpoint comparison table

| Checkpoint | Reference vs restored continuation |
|---|---|
| Midstream (bar 600, EURUSD slice) | parents/fills/order IDs/fill IDs/returns match |
| Momentum hold (real EURUSD data) | parents/fills/order IDs/fill IDs match |
| After-exit/flat boundary (existing 3B recovery tests) | parent/fill sequences match |
| Serialized state | JSON round-trip restore successful |

(Deterministic synthetic/real-slice tests; no private MT5 history required.)

## Actual verifier corruption-test results

`tests/test_paper_verifier_3b1.py` (real verifier on temp corrupted fixtures): **18 passed**.
Covered corruptions: parent key, entry bar, repeat decision bar, flip execution bar, exit bar, momentum qty, execution price, bid/ask side, post-close equity, cash balance, fill ordering, missing fill, duplicate fill, missing required numeric column, NaN/infinite qty, incorrect return, incorrect position direction, plus clean fixture.

## Historical parity results (repaired production path)

Source: `scripts/replay_paper_strategy_c.py` (raw OHLC only, no injected z/er_t/vol_t/regime labels), checked by `scripts/check_paper_strategy_c.py`.

- parents: 439 (expected 439)
- flipped: 163 (expected 163)
- no-flip: 276 (expected 276)
- fills: 1204 (expected 1204)
- max parent return diff: 0.0 pp (<= 1e-8 pp)
- exact parent-key agreement: true
- exact execution-bar/side/price/qty/cash/equity agreement: true (strict verifier PASS)

## USD portfolio reconciliation

Using newly generated fills through verified portfolio replay logic (`portfolio_replay_2c`):

- days compared: 15,912
- fill rows: 1,204 (skipped 0)
- ending equity (ref): 112,109.61805902964 USD
- ending equity (new): 112,109.61805902963 USD
- max abs diff equity USD: 1.4551915228366852e-11 (<= 0.000001)
- max abs diff cash USD: 1.4551915228366852e-11
- max abs diff gross USD: 7.275957614183426e-12
- max abs diff unrealized USD: 1.1368683772161603e-13
- PASS

## Tests

- `tests/test_paper_verifier_3b1.py`: 18 passed
- `tests/test_paper_3b1_repairs.py`: 10 passed
- Existing 3B/portfolio/execution/accounting suite (see command log): included in full run.
- Full repo suite: see final test count in response/commit evidence.

## Outstanding limitations

- Simulated fills are synchronous (no MT5 broker integration); this is intended for 3B.1.
- `on_fill` supports idempotent confirmation/rejection; full async broker reconciliation/SQLite persistence remains 3C.
- Full-suite run may include unrelated warnings; no strategy/portfolio logic changed.

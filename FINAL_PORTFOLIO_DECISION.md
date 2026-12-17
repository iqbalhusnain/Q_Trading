# 2C Final Portfolio Decision (Causal FX Correction)

**Baseline corrected:** `27203c6` (same-session closes incorrectly used for opening FX/equity sizing)  
**Frozen protocol:** `docs/PORTFOLIO_PROTOCOL_2C.md` (frozen at `2fdd251`; thresholds/rules unchanged by this correction)  
**Verified execution ledger source:** `29c8c12` lineage (`results/strategy_execution_v2/`)  
**Scope:** one primary portfolio configuration per strategy (A/B/C). No optimization, no alternative weights, no new variants. Full historical sample previously examined (not OOS).

## 1. What was corrected (causal)

`27203c6` converted/sized openings using same-date D1 close FX/marks. `19e44c2` corrected opening/sizing FX but still used same-day closing FX for exits. This descendant rerun corrects both:
- **Decision-time / sizing / fill FX (entries and exits, including flip closes):** previous available D1 close strictly before fill/decision date (no same-session close).
- **Entry equity/gross-exposure snapshot:** uses previous available bars/FX (causal), not same-session closes.
- **End-of-day mark FX/prices:** same-date D1 close/bid/ask marks for mark-to-market valuation (unchanged in role; explicitly separated from decision-time FX).
- Fill prices/times remain the frozen verified execution ledger (`29c8c12` lineage); only USD FX conversion timing is corrected.
- Frozen 2C thresholds/rules unchanged.

## 2. Acceptance evidence

### Evidence 1 - same-day close perturbation does not affect openings
Test: `tests/test_portfolio_2c.py::test_same_day_close_fx_asset_change_does_not_affect_opening_quantities` (PASS).

Method: ran Strategy A replay twice; second run changed only same-day closing FX source closes (USDCAD/USDJPY/USDCHF) and asset closes/asks (AUDCAD/AUDUSD/NZDJPY) on 2025-04-06 (a 6-entry simultaneous day). No prior-day bars changed.

Result: all fills before 2025-04-06 are identical (qty/price/realized_usd/cash_after/fx_rate). All opening quantities/fills/realized USD cash flows on 2025-04-06 are identical. End-of-day mark equity on 2025-04-06 differs (> $1) as expected because same-day marks changed. This proves decision-time sizing/FX is not using same-session closes.

### Evidence 2 - independent full daily equity reconstruction
Verifier: `scripts/check_portfolio_2c.py` (standalone; no MT5, no production accounting imports). It reconstructs every day's equity independently from exported fills + exported FX observations + local D1 position prices/marks (including days without fills), then compares to exported daily equity.

Result (all days, including no-fill days): daily cash+unrealized==equity identity mismatches = 0 for A/B/C.

| Strategy | Final equity (reconstructed) | Max daily equity reconciliation error | Max-error day | Daily identity mismatches | Open positions |
|---|---:|---:|---:|---:|---:|
| A | $105,632.330325 | 7.28e-11 USD | 2013-04-10 | 0 | 0 |
| B | $106,853.041911 | 8.73e-11 USD | 2024-07-19 | 0 | 0 |
| C | $112,109.618059 | 5.82e-11 USD | 2025-04-28 | 0 | 0 |

Corruption test: bad FX rate and bad fill realized_usd both detected (PASS).

Hand checks (causal rerun, matched):
- Non-USD cross: EURCHF 1997-07-22 buy, USDCHF prev-close source 1997-07-21 close 1.4845 => CHF->USD 0.673627 (inverse), qty 3314.155920, realized 0.
- Metal: XAUUSD 2016-03-01 sell, USD rate 1.0, qty -2.906030 @ 1240.256, realized 0.
- Simultaneous entry: 1997-10-22 AUDCAD+AUDUSD common pre-entry equity snapshot $99,511.954906 (1/28 sleeve $3,553.998390); AUDCAD qty 5021.570 (prev USDCAD 1.3916 => CAD/USD 0.718597); AUDUSD qty 5012.692 (rate 1.0). Same snapshot for both.
- C flip (AUDCAD signal 1207): entry buy 5422.328 @0.9443 (decision FX prev USDCAD 1.4277, 0.700427); flip_close sell @0.9080 (mark FX 1.4323, 0.698178) realized -$137.423, sleeve after close $3,448.978; flip_open sell 5408.590 sized from post-close sleeve / (price*mult*decision FX 0.702297 from prev 1.4239); exit buy @0.9236 (mark FX 1.4305) realized -$58.982; net -$196.405.

## 3. Corrected A/B/C results (causal)

| Metric | A hold | B early exit | C flip |
|---|---:|---:|---:|
| Ending equity ($) | 105,632.33 | 106,853.04 | 112,109.62 |
| Net profit ($) | 5,632.33 | 6,853.04 | 12,109.62 |
| CAGR | 0.0868% | 0.1050% | 0.1812% |
| Annualized vol | 0.761% | 0.646% | 0.485% |
| Max drawdown ($) | -6,939.03 | -5,891.31 | -1,488.93 |
| Max drawdown (%) | -6.68% | -5.67% | -1.44% |
| Daily ES95 (%) | -0.0915% | -0.0768% | -0.0649% |
| Daily ES95 ($) | -93.41 | -78.61 | -67.82 |
| Worst month | 2008-10 (-4.490%) | 2008-10 (-3.656%) | 2015-06 (-0.530%) |
| Avg gross exposure ($) | 2,036.86 | 1,689.13 | 2,072.84 |
| % days invested | 26.33% | 23.51% | 26.33% |
| Turnover (gross notional / avg equity) | 31.68 | 35.18 | 43.50 |
| Execution costs ($, explicit fees) | 0.00 | 0.00 | 0.00 |
| Fills / skipped | 878 / 0 | 976 / 0 | 1204 / 0 |

## 4. C criterion-by-criterion verdict (frozen rule at 2fdd251)

Frozen C rule (2fdd251): C requires **net > 0**, **net >= A + $1,000**, **net >= B + $1,000**, **max DD not worse than A by >10% relative**. No material unresolved accounting/data issue.

| Criterion | Threshold | C result | Verdict |
|---|---|---:|---|
| Net profit > 0 | > $0 | $12,109.62 | PASS |
| Net >= A + $1,000 | >= $6,632.33 | $12,109.62 (margin +$6,477.29 over A) | PASS |
| Net >= B + $1,000 | >= $7,853.04 | $12,109.62 (margin +$5,256.58 over B) | PASS |
| Max DD not worse than A by >10% relative | C DD% >= A DD% * 1.10 (i.e. not more negative than -7.349%) | C -1.444% vs A -6.681% (78.4% smaller, better) | PASS |
| Material unresolved accounting/data issue | none | max daily equity recon error <=8.73e-11 USD; 0 identity mismatches; 0 skipped fills; corruption tests PASS | PASS (no issue) |

**C frozen-rule verdict: PASS (all frozen C criteria satisfied).**

## 5. Context / caveats (do not override frozen rule)

- A/B do **not** pass their frozen absolute economic thresholds (A CAGR 0.087% << 2.0%; B CAGR 0.105% << 1.0%; B DD/ES improvement 15.1%/16.0% borderline but CAGR fails). A/B remain ARCHIVE by their frozen criteria.
- C's absolute economics remain small (0.181% CAGR on $100k over 55.9 years; avg gross exposure ~$2,073, 26.3% days invested).
- C outperformance is concentrated: named 3 opportunities contribute C-A +$6,225.66 of +$6,477.29 (residual +$251.63) and C-B +$3,078.90 of +$5,256.58 (residual +$2,177.68) on a fixed-ledger attribution (not simulated alternative path). Full sample was previously examined (not OOS).
- Financing/swaps assumed $0 (no swap history; limitation quantified). Fractional units allowed. Local D1 MT5-export histories.

## 6. Final verdict

**C (flip): PASS on frozen 2C rule at 2fdd251 (criterion-by-criterion above).**  
**A/B: ARCHIVE by their frozen criteria.**

Historical study ends with this verdict. (Per frozen protocol the project decision is rule-based; C meets its frozen rule but concentration/OOS caveats above remain material context for any next-step decision.)

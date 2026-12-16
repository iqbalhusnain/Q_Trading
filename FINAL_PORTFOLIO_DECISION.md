# 2C Final Portfolio Decision

**Commit:** `10df3c8` (this assignment; built on verified A/B/C commit `29c8c1263cb7f4eae1a6f3b365c0f12a6872e395`)
**Protocol (frozen before portfolio results):** `docs/PORTFOLIO_PROTOCOL_2C.md` (committed before replay)
**Scope:** one primary portfolio configuration per strategy (A/B/C). No optimization, no alternative weights, no new variants.

## 1. Experiment (frozen)

- 28 D1 instruments, verified A/B/C ledgers as execution schedule.
- $100,000 USD starting equity; 1/28 equity allocation per new entry; idle cash earns 0%.
- 1.0x gross-exposure limit on new orders.
- Identical sizing/capital rules across A/B/C. Signals/holding/exits/costs frozen.
- Shared-open exits processed before entries; simultaneous entries sized from one common equity snapshot (symbol/signal ordering deterministic).
- C flip close before momentum open; momentum leg sized from original position post-close sleeve USD value.
- Calendar: union of local D1 histories, 1971-01-03 to 2026-12-08 (15,912 days, 15,911 return days; 55.93-year span).
- FX conversion: actual historical decision-time-available same-date close rates from local D1 data (USD identity; USD-base inverse; cross via USDQUOTE/QUOTEUSD). Rates/direction/timestamp/source logged per observation.
- Marks: long at bid, short at ask; flat days included. Fractional units allowed (no broker contract metadata). Financing/swaps assumed 0 USD (no swap history in local data).

## 2. Verification (PASS)

Standalone verifier (`scripts/check_portfolio_2c.py`, no MT5 / no production accounting imports) reconstructs each account from exported fills + FX observations:

| Strategy | Final equity (reconstructed) | Max daily fill-vs-daily equity discrepancy | Daily cash+unreal==equity mismatches | Open positions at end |
|---|---:|---:|---:|---:|
| A | $105,489.167438 | 2.91e-11 USD (1999-02-04) | 0 | 0 |
| B | $106,767.120533 | 2.91e-11 USD (2008-11-14) | 0 | 0 |
| C | $112,002.065117 | 7.28e-11 USD (2007-10-08) | 0 | 0 |

Hand checks (independent arithmetic, matched exported rows):
- **Non-USD cross (EURCHF, 1997-07-22, buy):** USDCHF close 1.4855 => CHF->USD rate 0.673174015483 (inverse), qty 3353.888571, realized 0 on entry. Matches export.
- **Metal (XAUUSD, 2016-03-01, sell):** USD-quote rate 1.0, qty -2.989512104 @ 1240.256, realized 0 on entry. Matches export.
- **Simultaneous entry (1997-10-22, AUDCAD+AUDUSD):** one common equity snapshot $100,593.923429; 1/28 sleeve $3,592.640122; AUDCAD qty 5073.247 (rate 0.719011 CAD/USD, ask 0.9849); AUDUSD qty 5067.193 (rate 1.0, ask 0.7090). Matches export.
- **C flip (AUDCAD signal 1207):** entry buy 5395.088 @0.9443 (rate 0.704027); flip_close sell @0.9080 (rate 0.698178) realized quote -195.841707, USD -136.732371, sleeve after close $3,449.991083; flip_open short qty 5442.094 sized from post-close sleeve/rate/price; exit buy @0.9236 (rate 0.699056) realized quote -84.896681, USD -59.347535; net -$196.079906. Matches export.

Corruption test: bad FX rate and bad fill realized_usd are both detected by the verifier (PASS).

Constraint log: **0 skipped fills** for all strategies (gross-limit/no-sleeve never triggered). FX carried-forward observations: A 55, B 46, C 55 (29/23/29 unique dates), affecting 4 fills per strategy (0.46%/0.41%/0.33% of fills); carried rows are logged in `*_fx.csv` with `carried=true`.

Material limitations (quantified): no swap/financing history (financing assumed $0; effect unknown but positions average 20 D1 bars and gross exposure is low, ~2.0% avg of equity); fractional units assumed (no lot rounding); local D1 MT5-export history (not broker statement). None affected fill execution or accounting reconstruction; financing assumption is an unmodelled cost/risk.

## 3. Portfolio results (one table)

| Metric | A hold | B early exit | C flip |
|---|---:|---:|---:|
| Ending equity ($) | 105,489.17 | 106,767.12 | 112,002.07 |
| Net profit ($) | 5,489.17 | 6,767.12 | 12,002.07 |
| CAGR | 0.0847% | 0.1038% | 0.1797% |
| Annualized vol | 0.763% | 0.643% | 0.483% |
| Max drawdown ($) | -7,015.37 | -5,890.12 | -1,501.82 |
| Max drawdown (%) | -6.76% | -5.67% | -1.46% |
| Daily ES95 (%) | -0.0916% | -0.0767% | -0.0648% |
| Daily ES95 ($) | -93.43 | -78.47 | -67.75 |
| Worst month | 2008-10 (-4.565%) | 2008-10 (-3.677%) | 2015-06 (-0.532%) |
| Avg gross exposure ($) | 2,034.71 | 1,686.80 | 2,070.54 |
| % days invested | 26.33% | 23.51% | 26.33% |
| Turnover (gross notional / avg equity) | 31.66 | 35.17 | 43.49 |
| Execution costs ($, explicit fees) | 0.00 | 0.00 | 0.00 |
| Fills / skipped | 878 / 0 | 976 / 0 | 1204 / 0 |

Definitions (frozen): daily return = equity_t/equity_{t-1}-1 on calendar days; CAGR = (ending/start)^(252/return_days)-1 (252-day convention; 15,911 return days); ann vol = stdev(daily returns)*sqrt(252); max DD = min(equity-running peak), % of running peak; daily ES95 = mean of daily returns <= 5th percentile (historical non-parametric); ES95 $ = mean dollar change on ES days; turnover = sum(|fill notional USD|)/avg equity; % days invested = days gross exposure > 0.

Annual/cumulative evidence: `results/portfolio_2c/annual_returns.csv`, `results/portfolio_2c/equity_curve.png`. Key points: A ends 2025 at $107,636 then falls to $105,489 by 2026-12-08 (2026 return -1.99%); B similar but ends $106,767 (-0.09% in 2026); C ends $112,002 (+1.43% in 2026). A/B worst year 2008 (-5.00% / -4.32%); C worst year -0.32% (2011) and 2008 only -0.05%.

## 4. Economic questions

**A (baseline, after costs, long idle capital):** Net +$5,489 over 55.93 years ($98/year, 0.085% CAGR) on $100k. Gross exposure averaged only $2,035 (2.0% of equity); invested 26.3% of days (avg gross when invested $7,727, 7.55% of equity). Most capital was idle cash; the edge is too small to matter economically after unmodelled financing/slippage uncertainty.

**B (early exit):** Max DD improved by $1,125 (16.0% relative, $7,015 -> $5,890) and daily ES95 improved by 16.0% (-$93.43 -> -$78.47). It retained 123% of A net profit (+$1,278 more) but absolute return remains tiny (0.104% CAGR). Average gross exposure fell 17.1% ($2,035 -> $1,687) and days invested fell (26.33% -> 23.51%). **Comparison cannot cleanly distinguish timing skill from reduced exposure:** B carries less risk partly because it is flat more often; the DD/ES improvement is confounded with lower exposure.

**C (flip):** Net +$12,002 vs A +$5,489 (+$6,513) and vs B +$6,767 (+$5,235). Realized-P&L differences (fixed-ledger): C-A +$6,513, C-B +$5,235. Named three-opportunity contribution (fixed-ledger attribution, **not** a simulated alternative equity path):

| Opportunity | A net USD | B net USD | C net USD | C-A | C-B |
|---|---:|---:|---:|---:|---:|
| XAGUSD 3680 (2026-01-01) | -1,712.09 | -71.43 | +1,546.37 | +3,258.46 | +1,617.80 |
| XAGUSD 3651 (2025-11-28) | -842.26 | -116.84 | +572.73 | +1,415.00 | +689.57 |
| AUDJPY 4453 (2008-09-29) | -886.16 | -93.36 | +679.03 | +1,565.19 | +772.40 |
| **Named total** | **-3,440.51** | **-281.63** | **+2,798.13** | **+6,238.64** | **+3,079.77** |
| Total ledger difference |  |  |  | +6,512.90 | +5,234.94 |
| **Residual (total - named)** |  |  |  | **+274.26** | **+2,155.18** |

C's outperformance over A is almost entirely the three named trades (+$6,239 of +$6,513; residual +$274). Over B, the three named trades explain +$3,080 of +$5,235 (residual +$2,155). This concentration means C's portfolio result is dominated by a few extreme events in the already-examined historical sample.

## 5. Decision (against frozen criteria)

Frozen thresholds (from protocol): A needs net>0, CAGR>=2.0%, max DD<=20%, ES95 no worse than -1.0%, no material unresolved accounting/data issue. B needs net>0, DD improved >=20% or ES95 improved >=15% relative while retaining >=75% of A net profit and CAGR>=1.0%. C needs net>0, net >=A+$1,000 and >=B+$1,000, max DD not worse than A by >10% relative.

| Strategy | Decision | Rationale |
|---|---|---|
| **A** | **ARCHIVE** | Net positive but CAGR 0.085% << 2.0% threshold ($98/year on $100k; fails by ~24x). DD/ES within limits but economically negligible. |
| **B** | **ARCHIVE** | Net positive and retains profit; DD/ES improvement (16.0%/16.0%) borderline vs 20%/15% but CAGR 0.104% << 1.0% threshold. Also confounded by lower exposure. |
| **C** | **ARCHIVE** | Beats A/B by >$1,000 and DD is better; but CAGR 0.180% << 2.0% absolute economic threshold, and C-A advantage (+$6,239 of +$6,513) is concentrated in 3 named extreme trades in the already-examined sample. Not a robust prospective edge. |

No material unresolved accounting/data issue prevents the decision; the financing-assumption limitation is quantified and does not make any strategy close to the economic threshold.

## 6. Final verdict

**All strategies: ARCHIVE.** No strategy is frozen for prospective paper observation.

The mean-reversion execution research (A/B/C) is mechanically verified, but portfolio-level economics on $100k are negligible (0.08–0.18% CAGR) with most capital idle and C's apparent lift concentrated in three historical extreme events. This closes the 2C assignment; no further historical research assignment is launched automatically.

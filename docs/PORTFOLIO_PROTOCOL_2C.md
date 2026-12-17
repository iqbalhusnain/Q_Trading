# 2C Portfolio Protocol (frozen before portfolio results)

Status: frozen for Assignment 2C. This protocol is written before running the
portfolio replay. The verified A/B/C parent/fill ledgers are the execution
source; this experiment only sizes, converts, and accounts them in USD.

## 1. Decision question

Does any frozen strategy (A, B, C) deserve prospective paper observation, or
should this mean-reversion research direction be archived?

The full historical sample has already been examined during research. No result
from this replay is out-of-sample evidence.

## 2. Frozen experiment (exactly one primary configuration per strategy)

| Item | Value |
|---|---:|
| Strategies | A (hold), B (early exit), C (flip), verified ledgers from commit `29c8c12` lineage |
| Instruments | 28 D1 symbols (existing universe) |
| Starting equity | 100,000 USD |
| Allocation per new entry | 1/28 of account equity at entry decision (common snapshot for simultaneous entries) |
| Idle allocation | cash (USD), 0% interest |
| Gross exposure limit | 1.0x equity on new orders (new order notional + existing gross exposure <= equity * 1.0) |
| Sizing / capital rules | identical across A/B/C |
| Signals / holding / exits | frozen (verified ledgers) |
| Execution costs | as recorded in verified ledgers (spread embedded in execution price; explicit fees = 0.0 in ledgers). No added costs. |
| Configurations | one primary configuration only (no weight/parameter variants) |

## 3. Calendar, prices, FX, accounting conventions

- **Calendar**: union of D1 bars across the 28 instruments from the loaded
  local MT5-exported histories (`m15_data/*_D1.csv` via `mr_alpha.load_all`).
  Account is marked daily on every calendar date present in this union.
- **Fill prices**: taken from verified fill ledgers (`price`, `bid`, `ask`,
  `side`, `qty`, `multiplier`, `fees`, `bar`, `date`). Fills are the execution
  schedule; replay resizes quantities chronologically.
- **Mark prices**: open long positions marked at bid (`close` of symbol bar);
  open short positions marked at ask (`close + spread`). Flat days included.
  Marks are distinguished from fills in output (`event_type=mark` vs `fill`).
- **FX conversion (actual historical, decision-time-available; causal correction)**: P&L and
  notionals are converted to USD using historical D1 close rates from local data.
  **Decision-time / sizing / fill FX (entries and exits, including flip closes) uses the previous available D1 close strictly before the fill/decision date (no same-session close).**
  **End-of-day mark FX uses the same-date D1 close for mark-to-market valuation.**
  *(Correction note: 27203c6 used same-session closes for opening FX/equity sizing; a descendant rerun fixed openings but still used same-day close FX for exits. This rerun corrects both: all fill cashflows/sizing use previous-close FX; marks remain same-day. Frozen 2C thresholds/rules unchanged.)*
  - USD-quote symbols (AUDUSD/EURUSD/GBPUSD/NZDUSD/XAGUSD/XAUUSD): quote USD = 1.
  - USD-base symbols (USDCAD/USDCHF/USDJPY): quote->USD = 1 / USDQUOTE close.
  - Crosses: quote->USD via USDQUOTE close when available (USDCHF/USDCAD/USDJPY),
    else via QUOTEUSD close (AUDUSD/EURUSD/GBPUSD/NZDUSD). Conversion rate,
    direction, timestamp/date, source symbol and source close are logged per
    observation.
  - If a conversion source is missing for a date required by an open position or
    fill, the prior carried conversion rate is used and the event is logged as
    `fx_carried=true`; impact is quantified in verification report.
- **Fractional units**: allowed (historical broker contract metadata unavailable).
  Quantities are real-valued; no lot rounding.
- **Financing / swaps**: no swap/financing history available in local data;
  financing is assumed 0 USD. This is a material limitation and is reported.
- **Ordering**: at a shared open, process exits before entries. Simultaneous
  entries receive sizing from one common pre-entry equity snapshot; execution is
  deterministic (sorted by symbol, then signal_bar). C flip close is processed
  before C momentum open (already in verified ledger) and momentum leg is sized
  from the original position's post-close sleeve USD value.
- **Capital/data constraints**: if gross exposure limit or non-positive sleeve
  prevents a fill, the fill is skipped, logged (`skipped_constraint`), and its
  ledger P&L impact is quantified.

## 4. Primary metrics (reported for A, B, C)

Ending equity; net dollar profit; CAGR; annualized volatility; max drawdown
(dollars and %); daily ES95; worst month; average gross exposure; % days
invested; turnover; execution costs.

Definitions (frozen):
- **Daily return**: `(equity_t / equity_{t-1}) - 1` on calendar days.
- **CAGR**: `(ending/start)^(252/trading_days) - 1`, trading_days = count of
  daily returns.
- **Annualized volatility**: stdev(daily returns) * sqrt(252).
- **Max drawdown**: minimum of (equity - running peak), reported in USD and % of
  running peak.
- **ES95 (daily)**: mean of daily returns <= 5th percentile of daily returns
  (historical, non-parametric). Reported as % and USD (ES95% * start equity is
  not used; USD ES is mean dollar loss on ES days = mean(min(equity_t-equity_{t-1},0) over ES set)).
- **Turnover**: sum(|fill notional USD|) / average equity.
- **% days invested**: fraction of calendar days with gross exposure > 0.

## 5. Predeclared economic thresholds / decision criteria

Prior frozen acceptance criteria: none specific to portfolio USD accounting; the
2A/2B/2C criteria established execution correctness only. The thresholds below
are therefore new and are stated before seeing portfolio results.

Rationale for a $100,000 account: a result that does not clear ordinary research
and implementation friction is not worth paper observation. A 2% annualized net
edge is ~$2,000/year on $100k before unmodeled financing/slippage uncertainty;
below that the signal is economically indistinguishable from noise/cost error.

| Strategy | FREEZE FOR PROSPECTIVE PAPER OBSERVATION only if all hold | Otherwise |
|---|---|---|
| A | Net profit > 0; CAGR >= 2.0% ($2,000/yr on $100k equivalent); max DD <= 20% ($20,000); daily ES95 no worse than -1.0% ($1,000/day tail average on $100k); no material unresolved accounting/data issue affecting >1% of fills or >5% of traded notional | ARCHIVE |
| B | Net profit > 0; max DD improved vs A by >= 20% OR daily ES95 improved by >= 15% (relative), while retaining >= 75% of A net profit and CAGR >= 1.0%; no material unresolved accounting/data issue | ARCHIVE |
| C | Net profit > 0; net profit >= A + $1,000 and >= B + $1,000 on $100k; max DD not worse than A by more than 10% relative; no material unresolved accounting/data issue | ARCHIVE |

Any strategy failing its threshold is ARCHIVE. A "material accounting or data
issue" preventing decision is reported explicitly with quantified impact.

## 6. Predeclared influence diagnostic (fixed-ledger attribution)

Report contribution of the three named opportunities to portfolio P&L and to
strategy differences: **XAGUSD signal_bar 3680 (2026-01-01)**, **XAGUSD
signal_bar 3651 (2025-11-28)**, **AUDJPY signal_bar 4453 (2008-09-29)** (the two
previously identified silver trades and the AUDJPY trade).

Method: sum recorded USD P&L of those parent ledger entries from the portfolio
fills/realized P&L table (fixed-ledger attribution). Also show residual dollar
difference after subtracting those contributions from the recorded ledger
difference. This is **not** a simulated alternative equity path.

## 7. Required outputs

- `docs/PORTFOLIO_PROTOCOL_2C.md` (this file)
- `scripts/portfolio_replay_2c.py` (runnable replay)
- `scripts/check_portfolio_2c.py` (standalone verifier)
- `results/portfolio_2c/` compact ledgers (fills, daily marks/equity, FX
  observations, fees, cash/equity, summary table, chart)
- `tests/test_portfolio_2c.py` (verifier/hand-check/corruption test)
- `FINAL_PORTFOLIO_DECISION.md`

## 8. Scope limit

No optimization, alternative weightings, new strategy variants, or new research
assignment after this decision. If no strategy qualifies, archive the project.
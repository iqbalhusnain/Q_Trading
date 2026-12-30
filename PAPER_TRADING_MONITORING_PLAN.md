# Monitoring plan | Frozen Strategy C

Keep the [daily worksheet](PAPER_MONITORING_CHECKLIST.md) private. Use the
verified prospective start, never a test or installation date. A healthy
system executes the protocol faithfully. That alone says nothing about
whether future trades will be profitable.

## Daily, after a complete valuation

1. In **System Health** record UTC interval, connection, clock, heartbeat,
   last successful poll, unresolved data incidents and recovery status.
   Record scheduled downtime separately from outages. A missing heartbeat
   only bounds downtime between the last good and first recovered poll.
2. In **Market Readiness** record available symbol sessions divided by
   expected sessions. Distinguish verified closures from unknown gaps.
   Count required missing sessions and rejected quotes. Retain original
   timestamps and versions for every dispute.
3. In **Strategy Signals** and **Execution Quality** collect qualifying
   crossings, fresh opportunities due, simulated entries, flips, due exits,
   missed actions with reasons and outstanding overdue exits. A signal is
   not necessarily actionable. Count delayed fills separately from misses.
4. Log delay from scheduled time to execution, first observable quote,
   expected spread if captured before the decision and realized bid/ask
   spread. Use points per instrument. Report signed adverse slippage from
   the reference bid separately. Buying at the ask includes spread. Do not
   deduct it twice. Keep commission, financing and other uncertain costs
   UNKNOWN. Label any reliable modeled costs diagnostic only.
5. Check **Open Positions**, **Overview** and **Accounting and Recovery**.
   Reconcile USD equity to cash plus unrealized P&L, and daily P&L to the
   difference from the previous marked equity. Record gross and net exposure,
   decision-time cap rejections, drawdown, open parents, reconciliation
   error and last verified backup. Escalate any unexplained balance difference.
   The approved numerical error limit is USD 0.000001.

## Weekly, one row per week plus symbol detail

Use the all-parent export for closed results and the fill journal for legs.
Reconcile each entry and exit to its parent. Keep still-open trades separate.

| Measure | Calculation |
|---|---|
| Signal and trade frequency | Eligible crossings and new parents per 100 completed instrument bars, with raw counts |
| Execution conversion | Executed fresh entries divided by fresh opportunities due, with missed and blocked counts |
| Execution quality | Median, p95 and worst delay and signed slippage by symbol and direction |
| Win rate | Positive completed parent results divided by all closed parents, including flat results |
| Average win and loss | Separate arithmetic means of positive and negative parent USD results |
| Net expectancy | Sum of closed parent USD results divided by closed count, subject to known-cost coverage |
| Profit factor | Sum of gains divided by absolute sum of losses. No losses means insufficient evidence |
| Drawdown | Largest shortfall from the running marked equity peak, USD and percent |
| Flip contribution | Flipped count, reversal USD and momentum USD. Their sum must equal total parent USD |
| Reliability | Usable / expected symbol sessions, outage minutes or bounds, missed actions, unresolved incident count |

Report sample counts next to every rate. Do not interpret a positive ratio
from a few trades as proof of an edge. An absent denominator, missing ledger,
unknown cost or missing independent check is not a zero.

## Monthly, using all verified valuation dates

- Monthly total equity return is ending equity divided by the prior month
  end minus one. Use USD 100,000 as the first starting value. Cumulative
  return is ending equity divided by USD 100,000 minus one. Include idle
  days. Never divide by invested capital to report portfolio return.
- Capital utilization is the mean of daily gross exposure divided by that
  day's equity. Also give the invested-day share and peak exposure.
- Compute daily simple equity returns. Give their sample standard deviation,
  optionally annualized by the square root of 252 and explicitly labeled.
  Track peak equity across month boundaries. Report worst day, maximum
  drawdown and the mean of the worst 5% of daily returns, rounding tail
  count up. Display total returns and tail count.
- Report all trades plus the descriptive change in mean closed-parent
  USD P&L when excluding the largest winner or largest loser individually.
  Retain both trades in the official result. No strategy decisions change.
- Compare data availability, spreads, delay, slippage and missed opportunities
  with prior months. Identify whether changes stem from market conditions,
  data outages, sampling or execution. Leave unexplained items unresolved.

## Benchmark and interpretation

The frozen historical series covers roughly 56 years and 15,912 valuations.
It contains 439 parents (163 flips), 1,204 fills and about USD 112,109.62
ending equity. Historical CAGR was approximately 0.1812%, maximum drawdown
1.4442% and daily ES95 approximately -0.0649%. See the
[original decision](FINAL_PORTFOLIO_DECISION.md). Match units, horizon,
return definition and tail convention before comparing. If they differ,
report them separately. Prospective execution uses observable quotes and
can miss an opening. Never insert historical fills into the prospective ledger.

Write **insufficient evidence** for undefined metrics or conclusions that
the counts do not support. A single tail event is a descriptive loss, not
a reliable tail estimate. Report data gaps, the effect of exceptional trades,
overlapping exposure and unknown costs. Do not claim statistical significance
from a short sample. Do not introduce a new minimum-trade acceptance rule.

The [frozen review schedule](docs/PAPER_TRADING_PROTOCOL_V1.md) remains
30 days for operations, 90 for execution and reliability, 180 for preliminary
review, 365 for annual review and each 25 closed parents for statistics.
These reviews never authorize live trading or a parameter change.

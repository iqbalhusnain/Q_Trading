# Strategy C monitoring checklist and review template

Use only after separate authorization for prospective observation. Before
activation keep the start field blank and label every rehearsal SYNTHETIC.
Keep filled worksheets, account IDs, prices and diagnostic files private.
The [frozen protocol](docs/PAPER_TRADING_PROTOCOL_V1.md) governs every decision.
This worksheet does not set new performance gates.

## While the rollover recorder runs

- Leave the existing validation window open. Keep MT5 connected and the
  laptop awake on power. Do not start a second recorder or dashboard poller.
- The dashboard heartbeat belongs to the console. It does not prove the
  recorder is alive. The following read-only PowerShell check prints counts
  without printing prices. Run again after the next scheduled sample.

~~~powershell
$file = Get-ChildItem "$HOME\.qtrading\rollover\validation-*\samples.jsonl" |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
$file | Select-Object LastWriteTime, Length
$row = Get-Content -LiteralPath $file.FullName -Tail 1 | ConvertFrom-Json
$row | Select-Object connected, clock_ok
$row.observations | Group-Object quote | Select-Object Name, Count
$row.observations | Where-Object { $_.hold -or $_.error } |
    Select-Object symbol, hold, error
~~~

- Expect roughly five minutes between writes away from rollover, plus
  collection time. Near transitions the cadence increases. If growth stops,
  inspect the window, power and connection. Preserve the files. A sample
  with a future tick does not establish an executable quote.
- Check Windows separately with `w32tm /query /status /verbose`. Confirm
  recent successful sync, valid source, leap 0, valid stratum and no
  outstanding resync error. Investigate failures even if the console gate
  is green. A small stripchart difference alone is insufficient.
- Retain at least an hour after the last instrument actually transitions.
  Pair each predecessor and successor by symbol. Check M1 corroboration,
  first committed finalization, repeat agreement, duplicate count, clock
  and the first valid post-confirmation quote. Measure elapsed seconds from
  the witnessed instrument opening. Report any missing samples and remaining
  time in the original 300-second window. The recorder cannot prove fills.

## Daily operations

- [ ] Confirm environment, immutable start, correct release and last successful
  sync under Overview and System Health. Check heartbeat and scheduler.
- [ ] Market Readiness has 28 distinct symbols. Inspect quote age, last D1,
  session, revision, both FX columns and status. Distinguish a technical
  count from the operational gate. Check each blocked conversion source.
- [ ] Compare Strategy Signals and pending actions with actual eligible
  crossings. Check Open Positions for side, sleeve, parent and bars left.
  Confirm scheduled exits precede re-entry. No backdated entries. Escalate
  overdue exits for the first valid observable quote.
- [ ] Compare Trade History and Execution Quality against the journal.
  Record missing sessions, stale/future quotes, carried FX, disconnects,
  missed entries and overdue exits. Retain original decision evidence.
- [ ] After valuation compare marked cash plus unrealized P&L with equity.
  Daily P&L is the change from prior marked equity, initially USD 100,000.
  Check gross exposure, available capacity, drawdown and last independent
  reconciliation. Confirm backup verification and unresolved incidents
  under Accounting and Recovery.
- [ ] Pause new risk on suspect inputs. Follow the [operations guide](PAPER_TRADING_OPERATIONS.md)
  for suspension and recovery. Never clear flags or edit a ledger to resume.

## Weekly execution review

Group by symbol, side and entry, flip or liquidation. Include counts and
denominators. Measure delays from scheduled time to actual simulated fill.
Report median, p95 and worst delay, plus unfilled opportunities separately.
Use a contemporaneous pre-decision spread estimate only if recorded.
Realized spread in points is (ask minus bid) divided by point. Mark missing
expectations UNKNOWN. Report adverse slippage in points as (fill minus
reference open) divided by point for buys, reversed for sells. Reference
open is diagnostic only. Distinguish the reference difference from movement
against an executable side quote. Never add embedded spread twice.

## Monthly performance and frozen milestones

Count completed parents once, including both sleeves. Match the sum of
reversal and momentum P&L to parent P&L. Report momentum contribution in USD
and count flipped parents. Report net expectancy as total realized parent
P&L divided by closed parents. Do not treat unknown financing or commission
as confirmed zero. Include open unrealized P&L separately. Report maximum
gross/equity, decision-time cap refusals and peak-to-trough loss in dollars
and percent using the running high-water mark. Distinguish price drift from
a cap breach at allocation. Include idle valuations in returns. Report worst
daily return and mean of the worst 5% of daily returns with sample count,
rounding the number of tail observations up. Label thin samples descriptive.
Use N/A for an empty denominator. No inference from insufficient observations.

Schedule operational review at day 30, execution and reliability at day 90,
preliminary review at day 180 and annual review at day 365. Review statistics
every 25 completed parents. Weekly and monthly summaries supplement these
checkpoints. No automatic promotion or parameter changes.

## Copy this template into a private log

| Field | Observation |
|---|---|
| Environment, protocol, start UTC, period UTC, session count | |
| Heartbeat, last sync, clock evidence, symbols ready / 28 | |
| Eligible crossings / completed instrument bars, pending, entries | |
| Scheduled opportunities, missed count and reasons, overdue exits | |
| Expected / realized spread and adverse slippage in points by symbol | |
| Delay median / p95 / worst seconds and fill count | |
| Cash, equity, daily P&L, period return, unrealized USD | |
| Gross USD, maximum gross/equity, cap refusals, carried FX | |
| Current and maximum drawdown USD and percent | |
| Completed parents, winners, flips, reversal and momentum USD | |
| Net expectancy USD per parent, unknown costs | |
| Worst day, tail mean, tail and total return counts | |
| Data and accounting incidents, timestamps, affected symbols and actions | |
| Independent error, last verified backup, recovery status | |
| Reviewer, open issues, next protocol checkpoint | |

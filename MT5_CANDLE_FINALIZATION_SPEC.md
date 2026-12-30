# D1 finalization and recovery | 3F.3

## Rules

The provider boundary remains read-only. The production adapter uses
copy_rates_from_pos at position 0. D1 and M1 are separate fixed timeframes.
A monitor sample may describe a forming candle, but it cannot advance
strategy history. UTC source seconds and host receipt times are distinct.
No scheduling assumption is made from the Windows local date.

| State | Durable meaning | Next action |
| --- | --- | --- |
| FORMING | Latest D1 row excluded from completed history | Observe a distinct later opening |
| SUCCESSOR_OBSERVED | Strictly increasing source keys with a positive successor open no later than refresh start | Stage a pending record |
| PENDING_VALIDATION | Candidate, successor, receipt, window digest and subsequent checks in candle_checks | Reacquire on failure or restart |
| FINALIZED | Validated prices inserted into completed_d1 with the session witness and final evidence atomically | Permit other gates to evaluate |
| DISPUTED | Different accepted payload and replacement retained in revisions and candle_checks | Quarantine and operator review |

The first two states are source conditions. The pending record durably
captures the successor. A discrepancy against an unaccepted candidate
can resolve on fresh corroborated observations. Once a payload is accepted,
even a return to its prior price does not clear the dispute journal.

## Validation algorithm

1. Require positive, finite and consistent OHLC, nonnegative spread and
   positive tick volume. Validate the configured broker key and point.
   Reject duplicate or unordered timestamps, future openings, gaps in the
   overlapping accepted history and disappearance of a previous witness.
2. Exclude the last source row. Compare the first completed view with the
   stored payloads. Record any changes before abandoning the refresh.
   Ordinary identical incremental polls need only the short D1 read.
3. For new sessions commit pending evidence before requesting intraday
   bars. Request M1 back to the first new opening, capped at 50,000 rows.
   Require strictly ordered observations through the successor. Aggregate
   each closed interval from its observed opening inclusive to its next
   opening exclusive. Compare first open, maximum high, minimum low, last
   close, minimum spread and summed tick volume exactly. This convention
   was empirically checked across 28 instruments on this feed. If another
   feed does not match, stop and investigate. Never manufacture a minute.
4. Read another D1 window with three additional requested rows. Compare
   all overlapping completed prices and spreads, successor key and opening,
   and target volumes. A rollover or M1 mismatch keeps the candidate
   pending. A mismatch with already accepted values is a dispute.
5. Recheck the accepted series inside BEGIN IMMEDIATE before insertion.
   In one transaction insert new rows, publish the session and record the
   final evidence. No update or replace targets an accepted candle.
   Pending data is excluded from strategy, activation and FX checks.
   Quote timestamps earlier than their witnessed session are rejected.
   The execution consumer still samples its own quote after the decision.
6. Preserve WAL, FULL synchronization, separate feed and financial journals,
   immutable decision information and existing revision approvals. The
   new table and index are created additively by open_cache. Previously
   stored candles remain in place. A migrated feed checks its latest
   predecessor before taking the normal fast path.

A cold load compares all D1 history twice and checks the latest completed
session against M1. It does not claim M1 proof of years of warm-up data.
With a prior accepted history all newly arriving completed sessions need
intraday validation. A deep outage can exceed available terminal history.
Insufficient evidence means hold. A matching aggregate cannot prove the
absence of every missing minute, particularly if D1 and M1 are both stale
in precisely the same way. Persisted accepted changes still require review.

## Timing

No fixed wait or widened tolerance was added. The actual successor opens
the existing 300-second execution window. Validation and downstream work
consume that window. Confirmation after expiration does not authorize a
historical entry. The frozen overdue-liquidation and recovery paths remain
in force. A pending data hold can delay portfolio processing. Never substitute
an unverified mark or rate to work around it.

Two isolated incremental candidate rebuilds required about 1.35 and 1.38
seconds of summed per-symbol validation time for 28 instruments. Two cold
loads measured 7.82 and 7.45 seconds on the same basis. Those are warm
terminal measurements after the fact. They exclude monitor sleep, strategy
work and decision latency, and do not guarantee convergence at the next
real rollover. Where reliable confirmation takes 300 seconds or longer,
that opening is incompatible with a new entry.

## Evidence boundaries

The terminal's D1 and M1 data are corroborating views of one feed. Further
broker corrections can occur. No new policy permits automatically accepting
them. The exceptional forensic tick requests are offline evidence collection.
No tick-history or general method dispatcher was added to the runtime.

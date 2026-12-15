# Research protocol - repeated extreme deviations

Frozen parameters carried over from RESEARCH_PROTOCOL_REGIME.md / _ENTRY_SEQUENCE.md:
D1, 28 instruments, z window 96, entry +-2, ER 96, vol 63, percentiles 2,000/500,
20-bar hold, close signal / next-open execution, recorded spreads. No optimization.

## Origin (exploratory)

The hypotheses come from previously examined data (regime study + independent review).
They are retrospective, not confirmatory. Timing disclosure: the corrected matched-
opportunity experiment was first run in this session *before* this file was written;
no parameter was changed as a result of that run, and the tables in
RESEARCH_REPEATED_DEVIATIONS.md are the final rerun.

## Hypotheses

Primary:
- H3: exiting a mean-reversion position after a qualifying repeated crossing improves
  net expectancy relative to holding to the scheduled exit.

Secondary:
- H1: first eligible strong/high crossings have positive net reversal expectancy.
- H2: a repeated crossing during a position predicts deterioration of the remaining
  return.
- H4: repeated crossings carry positive net momentum expectancy.
- H5: flipping to momentum beats simply exiting.
- H6: 50 % de-risking improves the return/risk profile.
- H7: the momentum observation is driven by few extreme events.

## Event definition

Repeat = first later same-direction +-2 crossing, in the same strong/high cell,
strictly inside the open holding period (bar > entry signal, bar < signal + 20; the
scheduled exit boundary is excluded). Anchored to the accepted initial position, one
trigger per position.

## Tests

- Framework 1 (matched opportunities): all 439 accepted positions drive every strategy
  A-E; paired differences bootstrap over instruments (5,000 reps), BH over the 5 pairs.
- Framework 2 (executable) deferred: the matched design isolates the exit decision.
- Acceptance as in the previous protocol (CI > 0, >= 200 opportunities, >= 15
  instruments, survives 1.5x spread, leave-one-out).

## Stop rules

No parameter changes after results. Negative outcomes reported as such.

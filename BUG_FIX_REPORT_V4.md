# Bug fix report v4 - ABC final cycle (2026-12-15)

Verified before fixing; all numerical claims come from `results/abc_final_v1/`.

## Confirmed and corrected

1. **Mixed weighting in the paired estimate** (`entry_sequence.py`, matched
   opportunities). The reported point estimate was event-weighted while the CI came
   from instrument-level means. Now both are computed and reported separately with
   matching cluster-bootstrap CIs (`paired_estimates.csv`): B-A event +0.188
   [-0.056, +0.477], equal instrument +0.152 [-0.125, +0.488] - matching the
   independent review (+0.187 [-0.059, +0.476] / +0.150 [-0.125, +0.483]).

2. **Shared cost logic between reversal and continuation** (`event_return`). The
   continuation leg now uses the same single leg function as the reversal: buys pay
   the ask, sells receive the bid, spread of the execution bar, correct denominators.
   This was corrected in round 3; `event_return` keeps the corrected form and the
   matched strategies use the leg function exclusively.

3. **Reported conditional means could not be regenerated from the data files.**
   All ABC tables are now produced by `scripts/abc_final.py` from `matched_opportunities.csv`
   and written to CSV before printing. Reconciliation: A +0.363/+0.619/-44.54,
   B +0.550/+0.046/-12.92, C +0.717/+0.466/-18.11 - exact against the historical targets;
   worst-5 % means -12.13/-6.45/-7.77 exact.

4. **Extreme events.** The three named observations are verified against raw OHLC
   (XAGUSD 3680 on 2026-01-01, AUDJPY 4453 on 2008-09-29, XAGUSD 3651 on 2025-11-28).
   All are legitimate market movements (silver rally, Lehman); no data error found, so
   the primary dataset is unchanged. Their combined share of B-A is 98.8 %.

5. **Placebo direction/percentile.** The randomized-exit placebo derives the
   reversal sign from the recorded z at the signal bar (joined from
   events_corrected.csv), samples exit bars uniformly within the actual held window,
   and reports the percentile of the actual statistic among 1,000 draws. Result:
   actual B is at the 0th percentile for mean return and ES95.

6. **Duplicate family.** K equals A by construction and is labelled as such instead of
   being counted as an independent family in the multiple-testing set.

## Checked and found clean

- OHLC integrity: 0 malformed bars, 0 duplicate timestamps (28 D1 files).
- No equity recovery after bankruptcy (dead-account flag, tested).
- Spread imputation uses past observations only (tested).
- Trade log reconciles with equity (tested).
- Event export preserves signal/entry/exit timestamps.

## Impact on prior research

- Prior sequence-class q-values were invalid and are superseded.
- The B-A improvement estimate is unchanged in magnitude but is now correctly paired
  with its uncertainty; it is not significant.
- The reported ABC means/tail metrics are confirmed correct.

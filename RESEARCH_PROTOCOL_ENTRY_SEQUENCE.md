# Research protocol - entry sequence (first vs repeated crossings)

Frozen 2026-12-15, after reproducing the independent exploratory analysis and
**before** running the corrected-engine experiments. Deviations are reported in
RESEARCH_ENTRY_SEQUENCE.md.

## Origin of the hypotheses (all exploratory)

- H-E1: the first eligible +-2 crossing in a strong-trend/high-volatility cell
  has positive net reversal expectancy.
- H-E2: repeated same-direction crossings inside an ongoing extreme movement
  favor continuation.
- H-E3: the difference between first and repeated entries is statistically
  significant, not a small-sample artifact.

These arose from previous results (regime study + independent review), so they
are retrospective. No result below is a holdout.

## Data and parameters (unchanged from the regime study)

D1, 28 instruments, z window 96, entry +-2, ER window 96, vol window 63,
percentile window 2000 / min 500, fixed 20-bar hold, signal at close t, entry
at open t+1, exit at open t+21, recorded spreads (bid/ask: buys at ask, sells
at bid). No parameter optimization.

## Non-overlap variants (evaluated separately)

- V1 (within regime): the 20-bar lockout is applied to crossings that already
  pass the regime filter.
- V2 (across regimes): the lockout is applied to all crossings first, then the
  regime filter is applied. V2 is the executable strategy; V1 is the
  conditional statistic.

## Sequence classification (causal)

For each crossing: number of earlier crossings within the previous 20 bars
(1st, 2nd, 3rd, 4th+), same vs opposite direction to the previous one, |z|
higher or lower than the previous crossing (continued adverse vs partial
reversion), and whether the regime label changed. All from information
available at signal time.

## Statistical tests

- Per-class: mean/median net return, win rate, profit factor, MAE/MFE,
  skewness, 5% tail, bootstrap CI over instruments, BH over classes.
- First vs repeated difference: paired bootstrap over instruments.
- Strategies: cross-instrument t of the per-instrument mean net return, BH
  over all families reported.
- Event-weighted and equal-instrument-weighted means reported separately.

## Acceptance criteria

Same as RESEARCH_PROTOCOL_REGIME.md: CI > 0, >= 200 independent events,
>= 15 instruments, sign stable in 3 of 4 quarters, survives 1.5x spread,
leave-one-out CI > 0. A strategy additionally needs walk-forward confirmation
(purged, retrained) before any paper-trading claim.

## Stop rules

No parameter changes after results. A negative outcome is a valid result.

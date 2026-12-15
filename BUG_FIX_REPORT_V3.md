# Bug fix report v3 - repeated-deviation audit (2026-12-15)

All issues verified in the code before fixing. Tests: `scripts/test_research.py` and
`scripts/test_causality.py` (37 passing).

## 1. Momentum test population mixed four different things
- Original: family F (repeated same-direction crossings) pooled 3,931 events over all
  regimes, while the observation that motivated it concerned the 237 strong/high
  overlapping crossings.
- Corrected: four populations reported separately. Reproduction (gross continuation,
  from the committed events, strict repeat window): all repeats 3,931 / +0.032 %;
  strong/high overlaps 237 / +0.873 %; first repeat per position 163 / +0.947 %;
  remainder (total minus overlaps) 3,694 / -0.022 %. All match the independent review.
  The 163 vs 165 count is the scheduled-exit boundary: a repeat at exactly bar+20 is not
  a trigger (the position is already liquidating).
- Impact: the apparent momentum is concentrated in strong/high repeats; the rest is
  flat to negative.

## 2. Flip strategy selected on the future
- Original: strategy J was evaluated only on the 1,742 opportunities that later
  triggered a flip, while the early-exit strategy had 3,022 - a future-dependent
  sample.
- Corrected: every strategy is evaluated on the same 439 matched strong/high
  opportunities (Framework 1). Non-triggered opportunities hold the original position
  to the scheduled exit. Compounded accounting `(1+r_rev)(1+r_mom)-1`, not addition.
- Impact: C-A falls from an apparent large gain to +0.354 % (p = 0.35).

## 3. Costs at the wrong side
- Original: the momentum leg charged the spread at the exit for longs (it belongs at
  the entry) and the flip was an arithmetic sum.
- Corrected: one leg function for every strategy - long: buy ask, sell bid; short:
  sell bid, cover ask; spread of the actual execution bar; reversal and momentum
  returns compounded.
- Impact: J (flip) is no longer dramatically positive anywhere; the matched C-A is
  modest.

## 4. Manufactured p-values
- Original: `p = 2*min(ci_low>0, ci_high<0)` - a boolean, producing q = 0.0001 even
  when the CI contained zero.
- Corrected: null-centered instrument bootstrap p-values (2,000 reps), BH-adjusted.
  Sequence classes: p 0.13-0.89, q 0.54-0.89 - nothing significant.
- Impact: all sequence-class q-values of the previous report are void.

## 5. Overlapping combined-regime positions
- Original: strong/medium and strong/high were selected independently and concatenated.
- Corrected: one common chronological lockout after combining. Result: 919 events,
  +0.250 %, win 55.7 % (the independent approximation: 924 / +0.245 % / 55.74 %).

## 6. Timestamps dropped from the export
- Corrected: events_corrected.csv keeps signal/entry/exit dates, symbol, bars, regime
  at entry, z, extreme, execution spread, gross and net returns.

## 7. Further accounting checks
- Bankruptcy: the account is marked dead and no trade reopens (tested).
- Placebo: direction sampled from the actual extreme mix of the regime cell; the
  percentile of the observed mean is reported among 200 placebo means.
- Duplicate families: K is identical to A by construction and is labeled as such.
- Equity vs trade log reconciliation: tested.

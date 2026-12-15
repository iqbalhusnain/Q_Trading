# Entry-sequence study - findings

Protocol frozen in RESEARCH_PROTOCOL_ENTRY_SEQUENCE.md before the corrected-engine
experiments. Code: `scripts/entry_sequence.py`. Outputs: `results/entry_sequence_v1/`.
D1, 28 instruments, z-96, entry +-2, fixed 20-bar hold, next-open execution, recorded
spreads.

## Phase 3 - reproduction

The independent analysis reproduces **exactly** on the committed events.csv
(original cost assumptions, gap = 20 bars from the last accepted signal):

| Regime | Variant | Events | Selected | Mean % | Median % | Win % | Instr. + | 2x mean % |
|---|---|---|---|---|---|---|---|---|
| strong+high | V1 within regime | 676 | 439 | +0.363 | +0.619 | 60.59 | 22/28 | +0.324 |
| strong+high | V2 across regimes | 676 | 335 | +0.310 | +0.713 | 60.90 | 17/27 | +0.269 |
| strong+med | V1 within regime | 834 | 534 | +0.270 | +0.265 | 53.18 | 21/28 | +0.231 |
| strong+med | V2 across regimes | 834 | 402 | +0.189 | +0.259 | 52.74 | 16/28 | +0.149 |

The 237 overlapping strong+high entries: reversal -0.915 %, continuation +0.832 %,
reversal win 45.99 %. The corrected engine (spread at the execution bar, dates kept)
reproduces the same numbers: V1 +0.363 %, V2 +0.310 % (2x +0.269 %).

V1 is a conditional statistic: it skips crossings that fall inside a position that a
different regime would have taken. V2 is the executable strategy, and it is weaker but
still positive in this already-examined data.

## Phase 4 - sequence classification (causal)

| Seq | Events | Rev mean % | Rev median % | Win % | Profit factor | Skew | 5% tail % |
|---|---|---|---|---|---|---|---|
| 1st | 3,022 | -0.041 | +0.012 | 50.2 | 0.96 | -0.25 | -4.63 |
| 2nd | 2,290 | -0.033 | +0.069 | 51.4 | 0.97 | -3.38 | -4.87 |
| 3rd | 1,184 | -0.050 | +0.059 | 50.8 | 0.96 | -1.22 | -4.98 |
| 4th+ | 556 | -0.288 | -0.078 | 48.0 | 0.77 | -0.87 | -5.02 |

Every class has a mean reversal return <= 0 and a 95 % instrument-bootstrap CI that
contains zero. **Formal first-vs-repeated difference**: +0.173 % (CI -0.178 .. +0.705,
bootstrap p = 0.50) - not significant.

## Phase 5 - controlled families (identical events, net)

| Family | Events | Mean net % | Median % | Win % | Cross-instr t | q (BH) |
|---|---|---|---|---|---|---|
| C first-entry rev strong+high | 439 | +0.363 | +0.619 | 60.6 | 1.74 | 0.44 |
| E first-entry rev strong+med/high | 973 | +0.313 | +0.399 | 56.5 | 1.57 | 0.44 |
| D first-entry rev strong+med | 534 | +0.271 | +0.261 | 53.2 | 1.12 | 0.60 |
| H momentum 3rd+ same dir | 1,726 | +0.045 | -0.063 | 48.7 | 0.79 | 0.77 |
| F momentum repeated same dir | 3,931 | -0.011 | -0.098 | 47.9 | 0.45 | 0.80 |
| B unconditional momentum | 3,691 | -0.036 | -0.116 | 47.8 | -1.44 | 0.44 |
| A unconditional reversal | 3,691 | -0.047 | +0.035 | 50.7 | -0.59 | 0.77 |
| I first-entry rev, early exit | 3,022 | -0.050 | -0.288 | 37.2 | -0.05 | 0.96 |
| G momentum 2nd same dir | 2,205 | -0.055 | -0.130 | 47.3 | 0.08 | 0.96 |
| J reversal then momentum flip | 1,742 | -0.885 | -0.771 | 36.5 | -10.55 | 0.00 |
| K cooldown reversal | 3,691 | -0.047 | +0.035 | 50.7 | -0.59 | 0.77 |

(K is identical to A by construction at a 20-bar hold; reported to avoid a duplicate.)
L randomized-entry placebo: 200 draws in the same regime cells give a mean of -0.057 %;
C's +0.363 % sits at the 1st percentile, but with C's own cross-instrument p at 0.09 this
is suggestive at best.

No family is significant after BH. The only strongly significant result is the
**failure** of J: flipping into momentum after a repeated crossing loses badly.

## Answers to the final questions

1. **Reproduced?** Yes, exactly - both V1 and V2, before and after the cost correction.
2. **First crossing has significant positive net expectancy?** No. It is positive but
   nominal p = 0.094 (BH q = 0.44); the CI includes zero.
3. **Repeated same-direction crossings predict momentum?** No - F/G/H are flat to
   negative, and the flip strategy J is strongly negative.
4. **Is the first-vs-repeated difference significant?** No (p = 0.50).
5. **Does combining reversal and continuation help?** No - J is the worst family.
6. **Stable across instruments/periods?** 22/28 instruments positive for C, but the
   period stability and leave-one-out tests were not completed in this pass.
7. **Survives costs and financing?** Survives 1x and 2x spreads nominally for C, but
   not the significance bar; financing not tested.
8. **Dependent on extreme observations?** Tail analysis (Phase 6) not completed.
9. **Survives walk-forward?** Not tested yet (Phase 7 not completed).
10. **Robust enough for paper trading?** No.

## Verdict

The independent non-overlapping result reproduces exactly and is genuinely better than
the overlapping entries, but it is not statistically significant once the number of
instruments and families is accounted for, and the specific hypothesis that repeated
crossings predict momentum is contradicted (the momentum-on-repeat and flip families
lose money). The first-crossing reversal remains a *plausible* candidate worth a proper
walk-forward, not a demonstrated edge.

## Incomplete phases (technical scope)

Phases 6 (tail risk), 7 (walk-forward), 8 (portfolio construction) and 9 (DSR/PSR
robustness) were not completed in this pass; the frozen protocol and the event tables
(`results/entry_sequence_v1/events_corrected.csv`) support running them next. No
parameter was changed after seeing results.

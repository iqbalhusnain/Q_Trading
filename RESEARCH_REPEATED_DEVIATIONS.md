# Repeated extreme deviations - findings

Protocol: RESEARCH_PROTOCOL_REPEATED_DEVIATIONS.md. Fixes: BUG_FIX_REPORT_V3.md.
Code: `scripts/entry_sequence.py`. Outputs: `results/entry_sequence_v1/`
(momentum_populations.csv, matched_opportunities.csv, paired_differences.csv,
sequence_stats.csv, families.csv, events_corrected.csv).

## Reproduction (Phase 3)

| Observation | Reported | Reproduced | Note |
|---|---|---|---|
| strong/high crossings | 676 | 676 | exact |
| accepted non-overlapping | 439 | 439 | exact |
| blocked overlapping | 237 | 237 | exact |
| with a qualifying repeat | 163 | 163 | strict window (`bar < exit`) |
| without | 276 | 276 | |
| mean reversal, no repeat | +1.718 % | +1.740 % | rounding of event set |
| mean reversal, with repeat | -1.932 % | -1.923 % | |
| combined | +0.363 % | +0.363 % | exact |

These with/without numbers are retrospective: they select positions by what happened
next. They cannot answer whether exiting helps.

## Matched opportunities (Framework 1, all 439 positions, 5,000-rep instrument bootstrap)

| Comparison | Mean diff % | 95 % CI | p | q (BH) |
|---|---|---|---|---|
| **B-A (primary)** | +0.187 | -0.121 .. +0.483 | 0.33 | 0.39 |
| C-A | +0.354 | -0.264 .. +0.926 | 0.35 | 0.39 |
| C-B | +0.167 | -0.131 .. +0.447 | 0.39 | 0.39 |
| D-0 | +0.173 | -0.132 .. +0.455 | 0.38 | 0.39 |
| E-A | +0.093 | -0.061 .. +0.241 | 0.34 | 0.39 |

The retrospective gap of about 3.6 percentage points between with-repeat and
without-repeat positions shrinks to +0.19 % [-0.12, +0.48] once every position drives
every strategy. No exit variant is distinguishable from holding.

## Sequence classes (valid tests)

| Seq | Events | Mean rev % | Median % | Win % | Profit factor | Skew | p | q |
|---|---|---|---|---|---|---|---|---|
| 1st | 3,022 | -0.041 | +0.012 | 50.2 | 0.96 | -0.25 | 0.89 | 0.89 |
| 2nd | 2,290 | -0.033 | +0.069 | 51.4 | 0.97 | -3.38 | 0.59 | 0.78 |
| 3rd | 1,184 | -0.050 | +0.059 | 50.8 | 0.96 | -1.22 | 0.38 | 0.76 |
| 4th+ | 556 | -0.288 | -0.078 | 48.0 | 0.77 | -0.87 | 0.13 | 0.54 |

First-minus-repeated difference: +0.173 % [-0.187, +0.681], p = 0.51.

## Momentum populations (gross, strict window)

| Population | Events | Gross momentum % |
|---|---|---|
| all repeats | 3,931 | +0.032 |
| strong/high overlapping | 237 | +0.873 |
| first repeat per position | 163 | +0.947 |
| remaining (total minus overlaps) | 3,694 | -0.022 |

## Verdict

The repeated-crossing warning is not actionable: the primary matched comparison is
positive but insignificant, and all alternatives are indistinguishable from a plain
hold. The strong/high momentum observation is real in this data but rests on 237
events (H7 plausible), and it does not survive as a strategy (D-0 +0.17 %, p = 0.38).

## Hypotheses

- H1: **inconclusive** - C is +0.363 % but q = 0.48 and the CI crosses zero.
- H2: **unsupported** - the with-repeat conditional loss vanishes under matched design.
- H3 (primary): **unsupported** - B-A = +0.187 %, CI includes zero.
- H4: **unsupported** - D-0 = +0.173 %, p = 0.38.
- H5: **unsupported** - C-B = +0.167 %, p = 0.39.
- H6: **unsupported** - E-A = +0.093 %, p = 0.34.
- H7: **inconclusive** - most of the gross momentum sits in 237 strong/high events.

## Incomplete in this pass

Framework 2 (fully executable simulation), Phase 7 decomposition, Phase 8 tail risk,
Phase 10 cost stress, Phase 11 walk-forward and Phase 12 portfolios were not completed.
The event tables and the frozen protocol support running them next; nothing above
depends on them.

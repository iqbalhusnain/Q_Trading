# Extreme-event reconciliation

Sources: `results/abc_correctness_v5/extreme_event_reconciliation.csv`,
`execution_reconciliation.csv`, `decomposition_corrected.csv`.

## Accounting validity (verified)

The independent reference engine (raw OHLC, direction from sign(z), spread at the
execution bar, compounded flip) matches production for all 439 opportunities and all
three strategies: maximum absolute error 3.55e-15 percentage points, 0 failures.

| Observation | A | B | C | Error |
|---|---|---|---|---|
| XAGUSD 3680 (signal 2026-01-01) | -44.542302 | -1.872901 | +39.209015 | 0.0 |
| AUDJPY 4453 (signal 2008-09-29) | -22.080263 | -2.513191 | +17.052680 | 0.0 |
| XAGUSD 3651 (signal 2025-11-28) | -21.771595 | -3.037774 | +14.568220 | 0.0 |

The earlier audit's +44.4952 % "recomputed A" was produced by assuming a long
position; XAGUSD 3680 is a *short* reversal (z > 0) during a silver rally, so the
-44.54 % loss is the expected sign. The verification routine was wrong, not the data.

## Data validity (partially verified)

- Internal OHLC consistency: 0 malformed bars, 0 duplicate timestamps across 28 D1
  files; spreads non-negative after imputation.
- XAGUSD 3680 is dated 2026-01-01, a New Year's holiday. D1 bars are broker
  server-time; a holiday-dated bar is possible for a session spanning midnight but is
  suspicious. No external price source is available in this environment, so the
  observation is recorded as:

  **"Internally reconciled; independent market-price verification unavailable."**

  It is not classified as an error, and it is not deleted.
- The other two observations fall on ordinary sessions (2008-09-29 Lehman period;
  2025-11-28 silver rally).

## Concentration

Top-3 share of B-A: 98.79 %. Excluding the three largest improvements B-A falls to
+0.002267 pp (C-B to -0.010902 pp). This is an influence diagnostic, not an
executable rule: you cannot know in advance which repeats precede extreme moves.

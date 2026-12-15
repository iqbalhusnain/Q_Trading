# Regime-dependent mean reversion vs momentum - findings

Protocol frozen in RESEARCH_PROTOCOL_REGIME.md before the experiments.
Data: Exness MT5 D1, 28 instruments, full local history. Code:
`scripts/regime_alpha.py`. Outputs: `results/regime_alpha_v1/`.

## What was done

- Phase 1: six reported issues audited, fixed, tested (BUG_FIX_REPORT.md);
  unconditional MR baseline rerun.
- Phase 3: regime definitions exactly as predeclared (ER-96 terciles,
  vol-63 terciles, causal 2,000-bar percentiles, TP regime, alignment).
- Phase 4: 3x3 regime matrix x 8 horizons with instrument-bootstrap CIs and BH.
- Phase 5: 12 controlled families on identical +-2 crossing events with a
  fixed 20-bar hold, net of spread.
- Phases 6-10 (adaptive switching, walk-forward, portfolio construction,
  DSR/PSR robustness) are **not** completed in this pass and are listed as
  next steps at the end.

## Regime matrix IC, primary horizon 20 bars

| trend \ vol | low vol | med vol | high vol |
|---|---|---|---|
| weak | -0.013 | -0.010 | +0.010 |
| medium | -0.004 | -0.042 | -0.049 |
| strong | +0.012 | -0.091 (q=0.009) | **-0.148 (q=0.000)** |

Cell counts: 19k-34k bars, 26-28 instruments each. The reversal signal is
concentrated where trend strength and volatility are both high; weak-trend
cells carry no reversal information. This directly supports H3 and H5 and is
consistent with H4 (trend + extreme deviation -> reversal), though H4 as
stated is about *exhaustion*, which the negative IC alone cannot prove.

## Event returns (net of spread, 20-bar hold)

| Extreme | Reversal % | Continuation % | Cost % |
|---|---|---|---|
| high z | -0.128 | +0.045 | 0.041 |
| low z | +0.012 | -0.100 | 0.044 |

Fading overbought tops loses on average; fading oversold bottoms is flat.
There is no consistent reversal payoff at the event level even though the IC
is negative - the IC is carried by the middle of the distribution, not the
tails that traders actually experience.

## Controlled families (7,052 events, 28 instruments, identical entries)

| Family | Events | Mean net % | Median net % | Win % | Cross-instrument t | q |
|---|---|---|---|---|---|---|
| I strong+high momentum | 676 | +0.004 | -0.443 | 42.8 | -0.44 | 0.99 |
| L MA momentum baseline | 7,052 | -0.016 | -0.098 | 48.0 | 0.02 | 0.99 |
| H high-vol momentum | 1,544 | -0.018 | -0.316 | 45.0 | 0.06 | 0.99 |
| D strong-trend reversal | 2,901 | -0.024 | +0.081 | 51.7 | -0.46 | 0.99 |
| B momentum all | 7,052 | -0.026 | -0.098 | 48.0 | -0.09 | 0.99 |
| K trend-exhaustion reversal | 6,136 | -0.050 | +0.016 | 50.4 | -0.77 | 0.99 |
| A reversal all | 7,052 | -0.060 | +0.021 | 50.5 | -0.92 | 0.99 |
| E strong+high reversal | 676 | -0.085 | +0.349 | 55.5 | +0.19 | 0.99 |

No family is significant after BH. The mean-reversion families have positive
medians, win rates above 50 % and negative means: the classic negative-skew
profile - the tail losses of fading a strong trend exceed the many small wins.
Momentum families are flat to negative.

## Failed hypotheses

- H1/H2 at the event level: neither reversal nor continuation has significant
  net expectancy.
- H7: no regime-conditioned family is significant, let alone better than both
  unconditional strategies.
- H6 (instrument heterogeneity) was not tested beyond per-instrument counts.

## Final verdict (this phase)

Regime conditions do modulate the *predictive* relation (strong trend + high
volatility roughly triples the reversal IC), but the modulation does not
produce a significant, cost-surviving trading edge at the predeclared horizon.
The IC is real in the middle of the distribution; the tails that determine
profitability are not favorable.

## Next steps (protocol frozen, not yet run)

1. Walk-forward adaptive switching (5y train / 1y validation / 1y test, purged
   labels) with the same regime cells.
2. Secondary exit rules (trailing ATR, return-to-mean) on the promising cells.
3. Portfolio construction with currency-exposure control, DSR/PSR on the
   surviving candidates.
4. EURUSD momentum case study (Phase 7) across sub-periods.

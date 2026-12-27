# Historical paper replay specification, 3C.4

Frozen before the full replay at baseline cc6def454f65409acc6b6c7247c9c3fd841b4b11.
This is an engineering replication of Strategy C. The historical research decision
and the observation protocol remain unchanged. The coordinator and verifier use
no reference CSV. Only the separate reconciliation step reads those files.

## Clock and observations

- Use the 28 D1 exports defined by run_backtest.POINTS and the same decimal
  parsing and causal_spread function as mr_alpha.load_all. Positive recorded
  points times point size are retained. Missing/nonpositive spreads use the
  expanding median of positive observations to date, or zero until the first
  usable observation. No next-observation substitution.
- Use the sorted union of observed dates. Local indices start at zero for
  each instrument. A holiday, missing row or delayed inception produces no
  open, close, bar increment or trading opportunity for that instrument.
  Reject duplicate or disordered dates and unusable prices. Report unusual
  ranges, delayed starts, gaps and spread substitutions.
- D1 open and close are bids. Ask equals bid plus that local spread. Date
  labels use logical 00:00:00 and 23:59:59 UTC for open and completed close.
  These are ordering conventions, not observed tick timestamps. Only open
  and spread reach the opening callback. Only completed bars reach signals.
- Maintain separate last observations for instrument prices and conversion
  pairs. Decision marks and execution FX must predate the event date. At
  close use the latest observed close through that date. Never synthesize a
  tradable bar. USD identity is one. Invert USDCAD, USDCHF and USDJPY.
  Use AUDUSD, GBPUSD and NZDUSD directly for those quote currencies.
  Missing conversion history required for a trade or valuation is an error.

## Frozen execution and accounting

- Use StrategyCInstrument.on_bar_close from the first raw bar, including
  warm-up. The 96-bar z-score and efficiency ratio, 63-bar volatility,
  trailing 2000-bar ranks with 500 valid observations, extreme crossings
  and qualifying regime remain in production code.
- A qualifying signal at local b enters at b+1. Exit at b+21. Only the
  first eligible repeat executing strictly before expiry can flip. Close
  the reversal before sizing momentum. Retain the original schedule.
  At expiry liquidate before any eligible shared-open fresh entry.
- Follow portfolio_replay_2c.build_events. Exits and flip closes sort by
  symbol, then all openings together by symbol. One parent per symbol means
  no further tie within a phase. The synthetic default gives momentum
  priority so the historical path needs its own ordering. The reference
  terminal rule uses the final local open for any outstanding position.
  No reference terminal instructions may be read into the engine.
- Start flat with USD 100000. Use the common post-exit prior-mark equity
  times (1/28), 1x gross capacity and fractional units. After each opening
  recompute gross for the next cap using prior marks as in 2C. Momentum
  uses original allocation plus confirmed realized reversal P&L. Spread
  embedded, recorded fees zero, idle interest zero, no additional financing.
  Reference multiplier is one per economic unit. Production XAUUSD uses
  100 ounces per contract. XAGUSD and FX use single units. Compare signed
  quantity times multiplier. Reference and SQLite IDs have different
  namespaces. Join by symbol, local parent and leg in chronological order.
- The 2C fill report values remaining positions at that date's close even
  for intraday fills. Reconstruct that reporting view only after the close.
  Production fill equity uses the execution quote for the traded symbol and
  prior observations for other positions. Independently verify it separately.
  Daily long marks use bid and short marks use ask. Compare cash, unrealized,
  equity and gross/net on every union date to USD 1e-6. Report the first
  mismatching event and its parent history if reconciliation fails.
- Annualize using 252 divided by the number of daily returns. Drawdowns
  are equity less running peak, also divided by peak for percentage.
  ES95 averages returns at or below the empirical fifth percentile.

## Persistence and verification

Use separate HISTORICAL_REPLAY SQLite files with FULL synchronization.
Keep local bar indices distinct from the v4 session sequence. Journal each
completed session with observed markets and pre-execution intents. Use
compact snapshots and append-only history to avoid reserializing every
instrument's entire prior history at every close. Checkpoints must restore
actual coordinator and account objects from disk, including between flip
legs. Compare final states and deterministic ledger fields across runs.
The 3C.3 synthetic verifier assumed a shared index, same-day FX, one mark
per active symbol each session and untrimmed event IDs. Historical checks
must instead use local indices, retained observations, the bounded event
history and dated FX sources. No production financial helpers in verification.
Keep databases, raw observations and temporary files local.

## Preflight exception

The 1999-08-18 EURNZD export has a zero low. Keep it unchanged and count
the defect. High and low are audit-only fields for this D1 strategy.
Validate finite OHLC and strictly positive executable opens and closes.
Removing this session would shift every subsequent local index.

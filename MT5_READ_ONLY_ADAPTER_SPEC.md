# Read-only market data for frozen Strategy C

The four diagnostics share scripts/mt5_diagnostics.py. The universe and
local point/contract conventions come from scripts/run_backtest.py. Each
canonical name resolves by exact name, configured name or unique prefix
or suffix. Metadata must agree with both currencies, point precision and
positive tick, volume and contract constraints. Contract differences are
reported. Broker volume steps never round or size research positions.

The adapter binds only terminal lifecycle, connectivity, instrument discovery,
ticks and D1 data. There is no account object. Bid and ask are checked for
finite, positive and ordered prices. Tick milliseconds become UTC epoch
seconds. Observation and receipt times are separate. Quotes older than
the supplied age fail. The conservative weekend label covers Saturday
and Sunday before 20 UTC. Outside that interval an old holiday tick can
appear stale. A connection failure is distinct from either condition.

## Session rules

Read D1 from position zero, validate increasing broker timestamps, and drop
the newest row unconditionally. Each admitted candle has a later opening
on that same instrument. This can delay Friday confirmation until the
next broker session. No Pakistan midnight conversion, fixed daily duration,
holiday bar generation or forced cross-instrument alignment is involved.
Weekday gaps are candidates for review and can be holidays. A latest
completed open older than five days is flagged. Use raw broker spread
points times broker point. Local overlap uses the frozen causal imputation.

The first request covers 2097 rows including the forming row. ER needs
96 prior closes, volatility 63 and the regime needs 500 finite samples
in the trailing 2000. Minimum readiness is 596 closes with finite indicators.
The diagnostic computes the production indicators and StrategyCInstrument
regime directly. Signal comparisons use eligible threshold crossings before
position-dependent suppression. No fills or hypothetical positions are built.
A fresh direct or inverse USD pair is required for each non-USD quote currency.

## Cache and revision policy

A private SQLite WAL database journals each canonical/broker pair and UTC
opening timestamp with OHLC, price spread and ingestion time. A per-symbol
transaction admits only validated batches. Normal refresh requests elapsed
days plus overlap, minimum ten observations. Audit rereads the recent full
window. A revised observation is logged separately and blocks readiness.
The previous accepted history stays intact. Older revisions outside the
requested interval require separate inspection. Use one private cache per
feed. Preserve the original and investigate revisions before changing feeds.

## Momentum incident

A missing or mismatched open sleeve causes rollback and a separate durable
blocked incident. A previously committed flip close and its audit marker
remain intact. Replay checks the incident before staging. Explicit operator
review is required. Check the exact event identity in check_paper_recovery,
review the original allocation, reversal P&L and immutable journal, then
use recovery.reconcile_sleeve(path, run, identity, calendar) only after the
cause is resolved. This revalidates the committed prefix under writer lock
and marks the incident resolved. It never constructs a missing allocation.
An uncommitted close rolls back with the batch. The incident write is a
separate transaction and assumes a functioning writable disk.

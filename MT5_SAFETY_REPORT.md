# Read-only safety review

The adapter binds initialize, shutdown, terminal_info, symbols_get,
symbol_info, symbol_info_tick and copy_rates_from_pos. No login parameters,
account lookup, trading API, dynamic provider dispatch, execution switch or
terminal-setting changes are part of the interface. A terminal can launch
using an existing authorized session. Terminal metadata is reduced to the
connected flag. The operator controls terminal authentication.

Mock tests inspect the adapter API and source, pass a sensitive sentinel
through terminal metadata and compare the complete SQL dump of a private
paper account before and after refresh. Opening that account as a market
cache was rejected. The refresh path never calls a portfolio coordinator.
Tests also cover interruption, revised bars, duplicate timestamps, holidays,
UTC offsets, missing conversion sources, future prices and reconnection.
These checks concern the shipped adapter. Python itself is not a security
sandbox for unrelated code that imports a vendor package directly.

Reports omit raw prices, raw candles, terminal metadata, account details,
credentials and local paths. The console is for local operator inspection.
Only aggregate diagnostics and instrument specifications are checked in.

The sleeve regression removed the in-memory allocation after a separately
committed XAUUSD reversal closure at bar 634. The uncorrected restart
executed momentum automatically with zero incidents. Both missing and
altered allocations now yield one durable blocked record. Cash, confirmed
fills and the closure marker survive. Repeated restarts and duplicate opens
remain blocked. An explicit reconciliation test then completes the replay.
An intact-sleeve control still passes.

The original 3C.4 uninterrupted database passed independent re-verification
with zero daily equity discrepancy. The 3D run did not repeat a complete
56-year replay or the entire 18-kill matrix. The synthetic demo preserved
26 fills and 860 valuations with a maximum error of USD 1.82e-12.

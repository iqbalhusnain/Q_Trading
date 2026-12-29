# MT5 readiness resolution - 3D.1

Baseline 18e07b1. No prospective activation, account mutation, strategy
change or clock change. The EXNESS terminal supplied the observations.

## Time and causality

Windows Time was stopped. On December 28, w32tm /query /status reported
0x80070426. Three read-only stripchart samples against time.windows.com
measured the reference ahead of this host by 2.6249679, 2.6294588 and
2.6297270 seconds. Two follow-up probes on December 29 timed out. The
local offset is the main observed explanation. A separate broker clock
error cannot be quantified from ticks alone. The terminal call reads a
local snapshot. Its latency does not measure broker transport time.

A discontinuous first collection was discarded for distribution estimates.
The second recorded 37 rounds over 180 seconds during active trading on
December 29, with 20 to 37 distinct source times per instrument.
scripts/mt5_clock.py retains private UTC timestamps before and after the
call, unmodified source seconds, call latency, price validity, signed age,
offset and rejection reason. The published per-symbol summary uses
source minus receipt in milliseconds. Of 1036 ticks, 705 were initially
future, 331 immediately causal. No missing, crossed, stale or closed-market
samples. Range -18720.03 to +2765.20 ms. The largest per-symbol p95 call
latency was 0.196 ms or less.

The three-second wait cap is a time budget, never an acceptance tolerance.
Hold a valid snapshot until the host reaches its timestamp, read UTC again
and recheck age. A still-future or over-budget quote fails. Age in the
readiness table is at validation, offset at initial receipt. No live use
is implied. Have a Windows administrator restore trusted time synchronization
and verify the offset separately. No script changes system time.

## D1, FX and contracts

Only a later instrument-local broker opening confirms a close. The cache
also retains that successor. Estimate recurring session slots from the
preceding twelve weeks, requiring nine occurrences, then check the latest
seven slots for unexplained omissions. Slots use the nearest daily offset
from the observed opening to accommodate DST. The EXNESS Christmas exception
comes from the [broker schedule](https://get.exness.help/hc/en-us/articles/17923046759836-Holiday-trading-hours)
for FX and XAU/XAG. December 25 was closed, December 27 had a short
session. No gap was filled. This is a scoped schedule, not a complete
future holiday calendar. A late rollover is queried again and an unexplained
stale opening blocks readiness. The preliminary first pass found 26
symbols still reporting yesterday's open, producing two missing same-day
marks. The final series uses the rollover guard.

The FX check uses a validated prior D1 close for decision and the completed
date's close for marking. No current tick or strategy regime is required
on a conversion pair. The FX observation must have a compatible source,
a complete session and a valid positive close. The December 9 USDJPY
dispute is distinct from the independently confirmed December 28 close.
When a conversion is missing, readiness blocks instead of assuming parity.
This diagnostic does not post carried valuations. All eleven former
dependencies had usable sources (USDJPY six, NZDUSD three, AUDUSD one,
USDCAD one). USD identity alone receives a constant rate.

The research lot grid is 100000 base units for currencies, 100 ounces for
gold and 5000 for silver. The adapter rejects mismatches without a validated
alternative rule. It checks digits, point, tick and the volume grid. Gold
may have a tick of one or ten points. Fractional research sizing is unchanged.

## Reproduction

Use the private terminal path from MT5_SETUP_GUIDE.md. Run mt5_clock.py
with a new private output path and terminal path. Use the separate
candidate and repeat workflow in MT5_REVISION_POLICY.md. For the second
audit include --prior-working with the retained first working database
to compare the additional CADJPY revision. Run scripts/mt5_stability.py
with a new private directory, terminal path and the reviewed candidate
path. It uses SQLite online backup and three separate adapter connections.
Raw data stays private. scripts/mt5_acceptance.py takes the full JUnit
XML and original corruption matrix CSV as arguments.

The original December 9 changes were confirmed twice on each of two broker
dates. In the second comparison all 15 subsequent observations agreed.
The first working copy exposed a December 28 CADJPY close and spread
change. Both new downloads agree, but no subsequent completed session
was yet available for that change. The indicator comparison replaces each
disputed candle in isolation, keeping all other dates equal. All four
changed indicator values. None changed a regime or eligible crossing.
These are material price changes even without a signal flip. No approval
was inferred. Preserve all original information sets.

## Final terminal series

All three checks returned 24 stable READY out of 28, up from eight.
All 28 contracts, indicator histories, sessions, quote checks and both FX
checks passed. No closure or other technical block remained in that series.
CADJPY, GBPAUD, USDJPY and XAGUSD require manual approval. For the final
private candidate use init-v3.sqlite, with init-v4.sqlite as independent
repeat and check-v3 as retained working evidence. The earlier init-v1,
init-v2 and check-v1 files remain separate. See the seven aggregate evidence
files under results/paper_trading_3d1. Terminal readiness remains BLOCKED.

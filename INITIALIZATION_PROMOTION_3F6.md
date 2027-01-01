# 3F.6 controlled initialization

The active feed is `%USERPROFILE%\.qtrading\paper-console\feed.sqlite`.
Promotion is complete. Do not rerun the approval launchers or replace
the feed to resolve a subsequent disagreement. There is no paper account.

## Verification and scope

The pinned 28-item manifest, package fingerprints, original and replacement
bindings and receipt signatures were rechecked with the installed verifier.
A separate pass recomputed HMAC-SHA256 over the canonical stored payloads
and reconstructed the grouped digest. One individual receipt plus a group
of 27 covered 21 symbols. The signed volume evidence for GBPCHF includes
both six-field observations and both minute hashes.

Seven earlier decision rows were preserved. CADJPY already carried the
reviewed values in the working feed. Its original binding was independently
checked against the retained earlier source. Exactly 17 existing December
29 rows differed between the old and corrected working histories. The
December 30 batch added one session per symbol, including nine corrected
spread witnesses and one corrected volume witness. This is 28 signed
corrections, not 28 edits to the old file. All 24 symbols with approvals
verified and the other four histories were undisputed.

Two new MT5 windows matched the completed prefix and the final read also
matched. The first M1 view was stale on 27 forming histories, so the repeat
view was checked against tick aggregates. There were no remaining mismatches
on the intervals checked, including the prior December 31 XAUUSD issue.
The repeated views use one provider. A gap invisible to all three views
cannot be detected this way. December 31 is the successor witness for
December 30, never a confirmed candle in the promoted snapshot.

## Publication and rollback

The private directory `%USERPROFILE%\.qtrading\promotion-3f6` contains
`original.sqlite` (the full pre-publication operational snapshot),
`approved.sqlite` (the reviewed publication source), and checksums.
The independent reference, candidate and receipt snapshots are named
`prior.sqlite`, `stage.sqlite` and `receipt-copy.sqlite`. Keep the original
review folders and private key secure. Do not upload these artifacts.

Online SQLite backup captured the WAL. Integrity, foreign keys and matching
logical dumps were checked. With console, monitor and activation locks
held, the publisher compares the live database to its saved original,
checkpoints the WAL, prepares a single-file image in the same directory,
revalidates it, checks for SQLite sidecars and atomically replaces the
working file. It verifies the published hash before releasing the locks.
The operational file can change normally on subsequent monitoring polls.
The publication-time file checksum is not a perpetual checksum of live data.

A clone was published, reopened, reversed and compared to the original.
For an authorized **pre-activation only** rollback, stop the console with
`STOP_PAPER_TRADING.cmd`, confirm there is no paper account, preserve a
new verified online snapshot of the current feed and retain all intervening
evidence. Verify the original snapshot against its saved SHA-256. Use the
same locked compare-and-swap procedure in `validation/initialization_3f6.py`
with the current snapshot as comparison and a checked copy of the original
as replacement. Reopen and compare logical dumps. Never copy a main file
over an open WAL database, discard sidecars or roll back a financial account
using the market cache. The old disputes would again block initialization.
After interruption inspect the installed receipt links and backups first.

## Market closure and activation

The [broker holiday schedule](https://get.exness.help/hc/en-us/articles/17923046759836-Holiday-trading-hours)
lists FX close at 21:59 UTC December 31 and gold and silver close at 21:58.
Full reopening is scheduled for January 3 at 22:05 UTC for the covered FX
symbols and 23:05 UTC for the metals. Those are **03:05 and 04:05 PKT on
Monday January 4**. Actual observations govern. No valid fresh quotes or
new D1 successor were available during the holiday checks.

The January 1 gap would otherwise fail the seven-slot test on all 28
symbols. The closure applies only to the verified feed, after the scheduled
full reopening for the instrument and a genuine successor with December 31
in completed history. No earlier success, artificial candle, stale FX,
changed execution window or new approval is allowed.

1. Keep MT5 connected and Windows synchronized. Double-click
   `START_PAPER_TRADING.cmd` from the repository. It starts inactive.
2. Open http://127.0.0.1:8765 and check Market Readiness and System Health.
   Allow three new consecutive observations with all 28 ready. Require
   the operational gate to pass, the clock to be healthy and no holds.
   If blocked, keep the console inactive and investigate the reported reason.
3. Only when separately authorized to begin, use **Settings and Audit**
   then **Review activation** and type `START SIMULATED OBSERVATION`.
   The application rechecks eligibility, flat initialization, accounting
   and backup before activation. Verify the persisted start time and flat
   USD 100,000 balance. The activation step was not executed here.

## Installed application acceptance

The release record and 84 instrument observations are in
`results/paper_trading_3f6/`. The January 1 installed dashboard and
production gate agreed at 09:22:15, 09:23:46 and 09:25:19 PKT. Each
sample was connected, 0/28 ready and ineligible. Contracts, indicator
warm-up and reconnect evidence passed for all symbols. All quotes were
stale and all sessions lacked rollover confirmation. Six USD-quoted
symbols used identity conversion. Both FX checks for the remaining 22
were held. These holiday observations do not qualify as active-market
acceptance. No trade or activation request was made.

Clock checks returned true, false, true. The verbose service recheck
showed automatic startup, active time.windows.com (0x8), leap 0, stratum
5, error 0 and latest successful synchronization at 09:14:48 PKT. Five
subsequent offsets ranged from +0.233 to +0.263 seconds. The final
independent clock check passed. The cause of the middle failure was not
captured. Require fresh stable checks after the market reopens.

The full run passed 698 tests with separate copies of the verified
synthetic accounting databases. The focused rerun of the final calendar
and publication code passed 214 tests including 13 new cases, giving
711 distinct tests. All 294 corruption cases and 52 synthetic browser
checks passed. The inactive installed console was shut down gracefully.
The signed prefixes, clean feed and absence of a prospective database
were checked again after shutdown.

# MT5 D1 revision investigation | 3F.3

## Finding

**Confirmed failure mechanism.** The application finalized intraday snapshots
as completed December 29 bars after a monitoring gap. The returned D1 series
had already advanced to the successor. The assumption that its predecessor
must therefore be complete was false. The code selected the intended row.
It had no independent check on the contents of that row.

**Unresolved origin within the feed.** Terminal history resynchronization
after standby is a strong explanation. No retained synchronization trace,
second terminal, independent provider or broker audit log locates the stale
state inside the terminal versus upstream. There is no proof that the
broker changed 17 previously complete candles. A repeat API connection
to this terminal is still the same data source.

## Evidence and timing

All times in this section are UTC. System event timestamps are host readings,
subject to the then existing lag. No offset was applied to market timestamps.

1. The last retained monitor heartbeat on December 29 was 17:28:00. Windows
   Kernel-Power recorded standby transitions around 17:29 and event 506 at
   17:53:06. Event 507 followed at 01:10:08 on December 30.
2. The 17 stored closes all equal the last known bid over one common interval,
   **17:53:22.311 inclusive to 17:53:22.540 exclusive** on December 29.
   None of 11 unaffected closes matched that bid vector. We swept 22,584
   distinct tick timestamps in the 17:25 to 17:55 interval selected around
   the host power events. This is a reconstructed price cutoff within the
   searched interval, not a measured terminal freeze timestamp.
3. All 17 original opens, highs and lows also match the intraday prefixes
   built from complete minutes before 17:53 plus bid ticks through the start
   of the matching interval. Six later lows and one later high explain every
   extreme change. Sixteen original closes also occurred at earlier M1 closes.
   XAUUSD matched a tick but no earlier minute close. All 17 original spreads
   equal the minimum minute spread through the 17:53 minute. That minute
   includes seconds after the inferred cutoff, so its spread alone cannot
   establish the exact cutoff.
4. On this particular feed and date, all source openings were December 29
   00:00 and successors December 30 00:00. The disputed refreshes started
   between 01:10:18 and 01:12:39 after wake. The first monitor witnesses
   were journaled at 01:11:12 and 01:13:15. The next observations detected
   conflicts at 01:12:44 to 01:14:31, 111.655 to 146.084 seconds after initial
   ingestion. These are observations of a change, not broker edit timestamps.
   The old ingestion field records refresh start. The old monitor records
   poll publication, not the instant of the API response. The exact original
   requests, clock samples at ingestion and first server-side appearance
   of each successor are unavailable.
5. Across two fresh terminal connections, full windows and shorter windows
   of 8 and 17 rows agreed on all 28 revised or unchanged observations.
   Aggregation of the same terminal's M1 data matched all 28 resulting
   OHLCs, minimum spreads and tick volumes. This supports the later values
   without certifying them from another provider.

The original-versus-revised counts are **17 closes, 0 opens, 6 lows, 1 high
and 4 spreads**. Absolute close changes range from 4 to 8,043 broker points.
Spread conversion uses the symbol point. The display of a few floating
point deltas can contain binary rounding residue. Production comparisons
remain exact. No tolerance was introduced.

The key distinction is between snapshot age and API call time. Over an
hour had passed since the successor stamp when the stale prices entered
the cache. A fixed delay of a few seconds would not establish completeness.
The 3.6-second lag could reject otherwise current ticks. It cannot explain
a common price cutoff over six hours before the source session ended.

## Decision impact

The offline calculation retains the same starting history on both sides.
It computes sample z-score over 96 closes, 96-change efficiency, 63 daily
returns divided by current close, sample volatility and strict trailing
percentiles against the preceding 1,999 observations. It applies the frozen
terciles and crossings, and cross-checks classifications against the
repository implementation. No reference trades or simulated account are
used.

AUDNZD efficiency percentile rose from 0.323162 to 0.351176. Its trend
class changed from 0 to 1, with volatility class 2 unchanged. No other
December 29 regime changed. There was no change in eligible crossings or
entry directions. No same-direction qualifying repeat could newly schedule
a flip. No local bar was inserted or deleted, so existing 20-bar exit
indices are unchanged. These are conditional decisions from completed
history. There were no actual prospective parents or exits. December 30
was forming and subsequent strategy effects beyond the last completed
observation remain unmeasured.

The changed USDCAD inverse conversion affects AUDCAD, NZDCAD and USDCAD.
The NZDUSD direct conversion affects AUDNZD, EURNZD and GBPNZD. The
conversion deltas are per unit of quote currency for December 29 marks
and the next eligible decision. They cannot change prior December 29
opening decisions. Both conversion uses remain blocked on disputed data.

## CADJPY, December 28

The separate retained cache logged ingestion December 29 at 01:11:01
and conflict at 01:12:34. The close and spread changed. The original close
matches earlier bids near the prior standby event, including 17:01:25.406
on December 28. This single-symbol match is weaker evidence than the
17-symbol simultaneous reconstruction. Both fresh histories agree with
the replacement and completed successor. The raw z-score crossed +2
after revision (1.837092 to 2.015508), but both classifications were
low/low. Eligibility remained zero on December 28 and 29. The existing
decision remains pending.

## Reproduction and privacy

The private investigation directory is under the operator profile in
.qtrading/forensics-3f3. SQLite online backups captured committed state
from 24 market and monitor stores, including transactions visible through WAL.
Each passed integrity_check. The feed had a nonempty WAL. Backup captures
a consistent logical database per file, not uncommitted frames or a physical
image of a shared-memory file. Original sidecars were not removed. Capture
times, row counts and WAL sizes are in preservation.csv. Original raw prices,
tick and M1 histories, replacement values and full candidate hashes stay private.

Run the following in the repository with the installed Python environment
and the original private evidence directory. Use a fresh output directory
to avoid replacing the published comparison.

~~~powershell
python scripts/audit_mt5_3f3.py "$HOME\.qtrading\forensics-3f3" "$env:TEMP\mt5-audit-repeat"
~~~

The script reads retained prices, tick arrays, intraday bars, captures and
journals. In-memory replay uses the retained successor opening and reconstructed
M1 history. The old tick volumes were not retained. Both replay views get
the same later D1 volume so rejection must follow from the inconsistent
prices or spread. All 17 stale inputs were held and the 11 controls finalized.
This is a counterfactual replay, not a live rollover experiment.

See [hypotheses](results/paper_trading_3f3/hypothesis_matrix.csv),
[per-symbol differences](results/paper_trading_3f3/revision_summary.csv),
[timing](results/paper_trading_3f3/revision_timing.csv),
[impact](results/paper_trading_3f3/strategy_impact.csv) and
[replay](results/paper_trading_3f3/snapshot_replay.csv).

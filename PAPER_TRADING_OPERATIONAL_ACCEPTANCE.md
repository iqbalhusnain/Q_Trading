# Operational acceptance | 30 December 2026

**Blocked.** Engineering checks passed for this preparation. No initialization
promotion, prospective account, activation, service changes or startup automation.
No broker execution path. See [review](MT5_REVISION_RESOLUTION_REPORT.md) and
[measurements](results/paper_trading_3f4/acceptance_summary.json).

## Clock first

Manual W32Time was stopped following reboot. Status, source, configuration
and peers returned service error 0x80070426. No current leap, stratum, last
sync or selected peer available. Registry NTP target time.windows.com,0x9.
Ten stripchart responses had median +324.52 ms. That demonstrates reference
reachability from stripchart only. Service-specific NTP traffic and firewall
behavior are unproven. Earlier event 158 entries predate this boot. No evidence
that a clock correction or successful synchronization persisted.

In elevated PowerShell run:

    Start-Service -Name W32Time
    w32tm /resync /rediscover
    w32tm /query /status /verbose
    w32tm /query /source
    w32tm /query /configuration
    w32tm /query /peers
    w32tm /stripchart /computer:time.windows.com /samples:10 /dataonly

Require leap 0, valid external source and stratum, recent successful sync,
no resync error and passing application checks. If still failing check
Time-Service events and service UDP 123 access with the administrator.
Recheck after normal reboot. Startup policy changes require separate consent.

## Next observed transition

No retained recording spans a genuine post-repair rollover. On December 30
all 28 current D1 source openings were 00:00 UTC. Recent median spacing
suggests **31 December 2026 05:00 Pakistan time**. Actual session openings
may differ, especially metals or year-end closures.

* By 04:40 PKT, keep MT5 connected and the laptop awake on power. Double-click
  VALIDATE_MT5_ROLLOVER.cmd once. It uses the existing recorder capture and
  cadence with production refresh on a new private diagnostic cache under
  %USERPROFILE%\.qtrading\rollover. No account or approvals are used. Do
  not run a second recorder. No long-running capture is currently scheduled.
* Keep it open through at least 60 minutes after the last actual successor.
  Ctrl+C stops it, otherwise it finishes after about 30 hours. Retain all
  files privately. A restart creates a new folder. A gap is not evidence
  of timely processing.
* Compare transition receipt and first FINALIZED check against each actual
  witness. Inspect candle_checks timestamps and M1 evidence, repeat D1 views,
  holds, duplicate keys and subsequent samples. Only count a valid quote
  received after validation and sourced in that session. Measure remaining
  time from the original 300 seconds. Recorder sampling bounds availability,
  it cannot prove a runtime fill. Require fresh operational polling too.
* Smoke test took 6.45 summed validation seconds across 28 already closed
  candles. [Offline restart](results/paper_trading_3f4/offline_reconnect.csv)
  used retained December 29 prices with fresh volume and successor.
  Seventeen stale observations were held. Eleven controls finalized, including
  CADJPY on that date. After reconnect with valid data and duplicate delivery,
  each isolated SQLite journal showed one finalization. Real timing is pending.

## Installed application

The installed interpreter passed qualified() against the corrected release.
No dashboard listener, console or monitor writer lock was active. The old
disconnected health file was stale. Console.report on isolated fresh reports
showed 28 rows, connected, 10 ready, clock false and operational false.
[Three observations](results/paper_trading_3f4/observations.csv) were taken
with Monitor DRY_RUN on an online clone of the original console feed.
All contracts, mappings, warm-ups and calendars passed. Initial future ticks
4/2/4 passed only after causal revalidation. All 84 final quotes were valid.
Decision and mark FX each passed 22/28. The 17 disputes and CADJPY pending
review block all three runs. The actual eligible function returned false.
No approved operational copy exists for post-promotion tests.

Inspected INSTALL, START_PAPER_TRADING, CHECK_SYSTEM, BACKUP_PAPER_ACCOUNT
and STOP_PAPER_TRADING command files. No reinstall required. Start with
START_PAPER_TRADING.cmd, browse http://127.0.0.1:8765 and use CHECK_SYSTEM.cmd
while running. Use STOP_PAPER_TRADING.cmd before any approved migration.
Do not use the account backup button for market caches. Account verification,
recovery and backup were tested on fixtures only. No live browser or launcher
lifecycle was run against the original feed. Require review, controlled
promotion, rollover evidence, durable clock sync and three fresh stable
28/28 polls with the production gate passing before considering activation.

## Regression evidence

The sandbox denied 149 temporary fixtures in the first run. Retrying with
temporary storage yielded 199 passed. Final review module 23 passed including
seven more cases, 206 distinct passes, two dependency deprecation warnings.
No production files changed. Full research and repository runs were not
repeated. Prior [historical reconciliation](results/paper_trading_3f3/history_verification.json)
remains unchanged at 439 parents, 1204 fills and zero daily equity discrepancy.

## 3F.4 offline rehearsal | December 30, 2026, Pakistan time

**Not live readiness.** No actual authorization, working cache migration,
prospective account or activation. The operator started the validation
recorder at 12:18. Do not start another. Follow the
[monitoring checklist and review worksheet](PAPER_MONITORING_CHECKLIST.md).

The first three JSONL writes at 12:18:26, 12:23:31 and 12:28:36 were
connected with all 28 prior D1 checks FINALIZED each time. File sizes
26,782, 53,587 and 80,340 bytes. Raw quote readiness was 27, 27 and 28.
EURNZD then GBPUSD had a future tick. The recorder samples raw ticks,
without the monitor's bounded revalidation. Clock flags were false, true,
true. These samples precede the actual rollover and do not establish
execution timing. At this checkpoint the recorder was expected to cover
05:00 PKT December 31 if uninterrupted. Do not rely on that estimate to
decide whether a candle is complete.

Windows Time was running automatic, leap 0, stratum 5 and state Sync,
with a last good synchronization at 10:12:50 PKT. At 12:28 the latest
attempt still reported error 2 (stale data), despite a passing console
function and median +120.1421 ms over five reference requests. The peer
reported poll interval 17 out of range. Event 158 concerned the virtualization
provider and does not establish an NTP outage. Direct stripchart responses
cannot diagnose the service path. Keep the service under review. Use the
elevated resync and query steps above. No Windows settings changed.

### Isolated promotion and gate checks

- Recomputed all 18 candidate bindings and prior approvals. The original
  tables, review manifest hash, candidate fingerprint and private decision
  worksheet matched. No new approvals. Keep the 17 December 29 rows pending
  subsequent completion. CADJPY has December 29 corroboration.
- Replayed archived D1, minute and quote evidence without a terminal
  connection. On a private clone a lab-only table prevented production
  cache opening. SQLite TEMP decisions shadowed the real pending rows only
  for the rehearsal connection. Wrong digests failed. With XAUUSD withheld,
  readiness was 27/28. Rebuilding the simulated overlay after reopening and
  checking all decisions produced three 28/28 reports. The production
  eligible() function passed at the simulated receipt time with clock and
  build true. Clock false, unqualified build and expired evidence failed.
  A test-only USDCAD spread change caused a dispute and blocked AUDCAD and
  NZDCAD conversions, leaving 25/28. No historical production record changed.
- Separate workers exited abruptly after nine mock decisions and just before
  publishing a completed staging marker. The previous selection survived
  both. Retrying and rolling back the isolated marker succeeded. This tests
  the staged selection pattern, not a production directory swap. No temporary
  approval became a persistent operator record.
- The separate synthetic warm-up used 58,716 local observations, USD 100,000,
  no fills or open positions. Backup and restoration matched independent
  verification. A competing writer correctly raised RecoveryRequired. The
  first harness expected a lower-level exception. A focused rerun checked
  the actual exception and restored balances.

### Runtime and dashboard

The 70-session synthetic runtime completed four parents, one flip and ten
fills across 28 instruments, with 81 marks, no open positions, ending equity
USD 99,979.79199888985 and zero maximum independent error. The mid-run
backup, restore, restart and duplicate checks passed. A separate console
fixture showed two pending instruments and zero positions after bar 600,
then zero pending and two positions after 601. Both reconciled exactly.

80 focused tests passed with two dependency warnings. The non-synthetic
initialization test was deliberately excluded and the long end-to-end case
was run directly instead. 52 isolated browser checks passed including
ten views, financial comparisons, pause/resume, backup, restore and shutdown.
Synthetic emergency suspension, exposure cap and forced interruption were
covered by focused tests. Startup 6.07 s, browser load 0.63 s, state request
0.105 s, reported memory 194.9 MiB. No confirmed dashboard blocker. Last
sync describes a connected poll. Check individual symbols separately.
The dashboard does not supervise the standalone recorder.

### After the observed rollover

1. Retain coverage past the last actual successor, then inspect the complete
   sample sequence and consistent diagnostic snapshots. Check per-symbol
   ordering, first valid post-validation quotes, elapsed time, duplicate
   finalizations, unresolved holds and repeat stability.
2. Recheck Windows service health and the application gate. Revalidate all
   18 bindings and ten controls against two fresh downloads after the
   recorder is finished. Preserve the reviewed prefixes and report changes.
3. Obtain explicit individual decisions before any staged promotion. Follow
   the rollback procedure in the resolution report. Verify three fresh
   production observations, independent reconciliation and recovery gates.
   Stop before activation even if the operational gate passes.

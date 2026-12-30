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

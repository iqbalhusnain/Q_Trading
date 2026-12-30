# Pre-overnight rehearsal | December 30, 2026

**Operational status BLOCKED. Observation INACTIVE.** This report covers
isolated preparation only. The operator deliberately stopped the daytime
recorder. No recorder was launched for this work. No approval was applied,
no production cache was changed and no prospective account was created.

## Reading the results

| Evidence | What was actually verified |
|---|---|
| [Summary](results/paper_trading_3f4_preparation/summary.json) | Separate offline, synthetic and terminal evidence |
| [Regression counts](results/paper_trading_3f4_preparation/regressions.csv) | 574 repository tests plus 30 separate new tests, 604 distinct passes |
| [Financial comparison](results/paper_trading_3f4_preparation/financial_reconciliation.csv) | Cash, equity, realized and unrealized P&L, exposure and drawdown on every synthetic date |
| [Browser checks](results/paper_trading_3f4_preparation/dashboard_validation.csv) | 52 passes on the installed synthetic backend at 1920 by 1080 |
| [Daytime recording](results/paper_trading_3f4_preparation/closed_recording.json) | 12 samples of 28 instruments. No overnight transition |
| [Clock](results/paper_trading_3f4_preparation/clock.json) | Ten offsets, median +147.1954 ms. The clock gate and service error differed |

The repository run took 1,090.25 seconds. Two dependency deprecation
warnings were present. The run intentionally excluded test_isolated_activation
and test_initialization because they exercise prospective-mode files. No
unfiltered full-suite claim is made. Production code, release qualification
inputs, Strategy C parameters and research artifacts did not change.
Independent verifier, corruption matrix, history, parity, recovery, missing
and invalid sleeve quarantine, MT5 safety and staggered execution passed.
The corruption matrix runs many mutations inside one pytest case. The
[accepted historical result](results/paper_trading_3f3/history_verification.json)
remains 439 parents, 163 flips, 276 without flips, 1,204 fills, 15,912
valuations, 8,871 marks and USD 112,109.61805902966 ending equity. No new
historical research run was performed.

## Clock and terminal

W32Time now runs automatically. Earlier manual startup left it stopped
after the prior reboot. Current post-change reboot persistence remains
unverified. Status showed leap 0, stratum 5, state Sync and a time.windows.com
peer. Last good sync was 10:12:50 PKT. A later attempt reported error 2,
stale data. The service reported peer interval 17 out of range. The local
special polling interval was 32,768 seconds. The configuration query was
denied, so effective policy needs an administrator check. Event 158 concerned
a virtualization provider. This does not establish NTP failure. Direct
stripchart responses do not establish success from the service's network
path. No firewall or clock changes were made.

The application checks source, leap, presence of a previous sync and three
reference offsets. It passed on recheck but does not establish the success
of the latest resync. Keep the independent service check on the acceptance
list. In elevated PowerShell run the following before the overnight test.

~~~powershell
w32tm /resync /rediscover
w32tm /query /status /verbose
w32tm /query /source
w32tm /query /peers
w32tm /query /configuration
w32tm /stripchart /computer:time.windows.com /samples:10 /dataonly
~~~

If error 2 persists, ask the administrator to inspect peer polling policy
and NTP service traffic. Do not disable firewall protection or apply a
manual offset. No evidence isolated a specific network or server fault.

## Historical decisions and promotion

Rechecked the original backup, original working tables, candidate file,
manifest SHA-256, individual histories, recorded replacements, preserved
prior decisions and pending bindings. Two additional read-only requests
using different D1 and M1 windows each matched 58,716 candidate observations.
Contract specifications and mappings agreed. Terminal company and latest
server evidence agreed with the private manifest. Repeated requests use
one terminal feed. They are not independent sources.

The private decision table is in the review directory documented in the
[checklist](PAPER_TRADING_PRE_ACTIVATION_CHECKLIST.md). It contains 18 exact
Class A bindings and blank operator references. No new discrepancies were
found. The latest completed D1 remained December 29. CADJPY has a completed
successor after December 28. The other 17 await December 30 completion.
AUDNZD changed trend class and CADJPY gained an ineligible raw crossing.
No eligible decision changed. USDCAD and NZDUSD remain disputed conversion
sources for six symbols. See the [individual review](MT5_REVISION_RESOLUTION_REPORT.md).

### Disposable decision sequence

1. Used a fresh SQLite online clone with an extra lab-only table rejected
   by production cache opening. The test shadowed decisions in SQLite TEMP
   storage. No synthetic row was appended to the genuine journal. Closing
   the test connection restored the original pending view.
2. Rejected incorrect digests. With one decision absent, XAUUSD remained
   held at 27/28. Replayed each individual test decision and checked
   duplicates. All 18 approved test prefixes survived reopening with the
   explicitly restored lab overlay. Mutating each last close independently
   returned REVIEW_REQUIRED. Backup and restore retained the underlying
   pending rows. The overlay was only reloaded in the isolated lab.
3. The earlier [interruption rehearsal](PAPER_TRADING_OPERATIONAL_ACCEPTANCE.md)
   stopped workers after nine decisions and just before marker publication.
   Neither changed the working selection. A retry and isolated marker
   rollback succeeded. This is evidence for staging, not a real application
   directory cutover. Only a verified complete clone may be published.
4. Three archived quote sets and recorded bars produced 28/28 each using
   production inspection and eligible() at simulated receipt times.
   A USDCAD spread mutation restored the dispute and blocked AUDCAD and
   NZDCAD, leaving 25/28. Stale evidence, changing fingerprints, missing
   FX, invalid release qualification, missing confirmation and an
   unsynchronized clock all failed. No account arose from gate success.
5. A separate runtime_lab initialized with 58,716 completed observations
   started flat at USD 100,000. A second writer was rejected. The restored
   verified backup matched. Damaging the seed checksum of another copy
   suspended the console on two restarts and blocked Resume. Financial
   verification and writer exclusion are distinct checks outside eligible().

## Execution, interruption and recovery

The augmented deterministic exercise used the production runtime for
70 sessions, 28 instruments, both directions, EURCHF, EURUSD, USDJPY,
XAUUSD and XAGUSD. The silver stimulus was a scaled synthetic metal price
path. No research prices or parameters were edited. It produced 6 closed
parents, 3 flips, 18 fills, 122 marks, one carried mark and zero remaining
positions. Equity ended at USD 100,102.26315826939. Independent maximum
error was USD 0.00. The verifier checked fill identity, signed quantities,
causal FX, realized and unrealized results, cash postings, modeled fees,
exposure, marks, daily balances and strategy state. Spread is embedded.
Unknown broker charges remain unknown.

Coverage included simultaneous entries, restart at a flip, replayed
deliveries, backup restoration, missed opportunities, pause/resume and
shutdown. Separate production tests exercised binding exposure limits,
missing original allocation quarantine and emergency suspension. A six-day
absence did not invent entries. Missing a liquidation or a flip over several
sessions led to closure on the valid return observation with the original
scheduled timestamp and no late momentum. A worker terminated inside a
completed-bar insert. Restart recovered the pending validation without a
partial candle, and retry plus duplicate produced one accepted row.
Sleep, travel and connectivity changes were modeled by gaps, disconnects,
failed samples and process restarts. No physical suspension or power loss
was performed. Exact downtime inside a gap is unknown.

## Rollover analysis

Run **ANALYZE_MT5_ROLLOVER.cmd** after the recording ends. It uses installed
Python, selects the newest validation samples file, opens its database and
the review candidate read-only, and writes a unique private analysis JSON.
To select an older recording from the project root in PowerShell use:

~~~powershell
& "$HOME\.qtrading\venv-3f\Scripts\python.exe" validation\analyze_rollover.py "FULL_PATH_TO_VALIDATION_DIRECTORY"
~~~

Exit 2 requests review of incomplete evidence or anomalies. Exit 1 means
analysis failed. Exit 0 is diagnostic only. Confirm the folder dates.
Review first and last sample times, gaps, counts, duplicates, clock flags,
per-symbol transitions, revision journal and matched history. The first
and last samples bound recorded coverage, not exact process uptime. Normal
daytime sampling can exceed 300 seconds. Check gaps near each opening.
The database journal timestamp precedes commit. Return from refresh is the
conservative confirmation bound. The first qualifying quote must come from
a later sample, be valid, connected, clock checked, causal and fresh.
The analyzer never submits an order or changes a decision.

Four initial analyzer tests caught a same-timestamp ambiguity. The first
sample's tick always precedes its validation, even with equal timestamps.
The correction excludes that tick. Tests at 5, 299, 300 and 301 seconds
then passed. A local replay of retained D1 and M1 history with synthetic
clock and quote timing finalized 28 predecessors once each. Combined
processing was 1.973 seconds, slowest symbol 0.108 seconds. The test
deliberately omitted most of the hour and all 28 follow-up gaps were flagged.
The 291 seconds remaining in this fixture came from a synthetic second
quote at +9 seconds. It is not an overnight latency estimate.

The closed daytime recording had zero disconnects, two failed clock samples,
13 raw future quotes and zero transitions. All 58,688 overlapping keys
matched the reviewed copy. No journal revision was present. A raw future
tick is unusable at that observation. Only real overnight evidence can
establish how quickly confirmations and valid quotes become available.

## Dashboard, launchers and broker boundary

The installed Python 3.13 interpreter matched all 18 pinned versions and
pip check passed. The installed backend ran in lab mode with an isolated
port and accounts. Dark and light screens, all ten views, startup, duplicate
launch rejection, protected actions, account figures, backup, restoration,
shutdown and both downloads passed. Separate checks compared CSV and Excel
fields for all four closed parents in a second fixture. A browser test fed
two synthetic console states with archived health rows into the installed
UI. All 28 revision and FX statuses, blocked gate, clock, two pending actions
and two later open positions were visible. No live account or real browser
session was opened. [Performance](results/paper_trading_3f4_preparation/performance_metrics.csv)
was 2.34 s startup, 0.30 s browser, 0.093 s state and 107.2 MiB RSS.

CHECK_SYSTEM.cmd and STOP_PAPER_TRADING.cmd succeeded against a disposable
backend. BACKUP_PAPER_ACCOUNT.cmd failed safely before initialization and
succeeded with a synthetic ledger. The lab used paths containing spaces.
INSTALL.cmd and START_PAPER_TRADING.cmd were inspected without reinstalling
or starting a production poller. Default-browser auto-open was inspected
in code and browser behavior tested headlessly. VALIDATE_MT5_ROLLOVER.cmd
was inspected only. The new analysis launcher was executed offline.

The MT5 production boundary binds initialization, shutdown, terminal info,
symbol discovery and specs, tick reads and rate reads. Static checks across
paper modules and entry points, provider allowlist tests, credential privacy
tests, account isolation tests and rejection of a trade command found no
reachable broker trading capability or live switch. Standalone research
utilities are outside the application entry path. No raw histories, private
manifests, credentials, account identifiers or database files were staged.

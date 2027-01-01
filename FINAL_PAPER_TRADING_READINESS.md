# Strategy C | 3F.3 revision investigation

**Engineering PASS. Data integrity BLOCKED. Operational readiness BLOCKED.
Prospective observation INACTIVE.** This section supersedes prior assessments.

The acquisition defect is confirmed. The 17 December 29 closes all matched
one earlier market snapshot over a 229 ms interval. No unaffected controls
matched. Both the terminal and the broker could be involved in delivering
stale data. Exact upstream attribution remains unresolved. A successor alone
no longer finalizes the latest D1. The new cross-check held all 17 stale
replays and finalized all 11 controls. AUDNZD changed trend class without
changing an eligible signal. No revision was approved.

Three consecutive installed-environment checks on December 30 at 02:06:20,
02:07:50 and 02:09:23 UTC gave **10/28 each**. The production dry-run
monitor used the logged-in terminal on an isolated online backup. It did
not replace the live working cache or start a second financial writer.
All 28 mappings, contracts, session checks, indicator warm-ups and quotes
passed in all three polls. 22 passed both FX checks. The 17 disputes plus
the separate CADJPY review block readiness. A passing session check verifies
coverage and does not resolve disputed prices.

Windows Time was running with manual startup. Five offsets ranged from
+5.1637 to +7.4212 ms. At 07:14 local time the service still reported
leap 3, stratum 0, last successful sync 06:44:25 and last resync error 1.
The application clock gate remained closed. The previous directions to
enable a disabled service no longer describe the current configuration.
Use the [current operations guide](MT5_REVISION_OPERATIONAL_GUIDE.md).

The full regression run passed 551 cases with two deprecation warnings.
The final MT5 run passed 75 cases, including two added after full-suite
collection for duplicate audits and dispute labels. Across both runs 553
distinct pytest cases passed. All 294 corruption cases and 52 browser
checks passed. Independent historical verification reproduced 439 completed
parents, 1,204 fills, 15,912 daily valuations, ending USD 112,109.61805902966
and zero daily discrepancy. The synthetic 70-session account also had zero
daily discrepancy. The installed interpreter matched the release fingerprint.
Restart the console gracefully to load the release. Keep it inactive.

See [root cause](MT5_REVISION_ROOT_CAUSE_REPORT.md),
[finalization rules](MT5_CANDLE_FINALIZATION_SPEC.md),
[per-instrument observations](results/paper_trading_3f3/readiness_observations.csv)
and [release evidence](results/paper_trading_3f3/acceptance_summary.json).

## Earlier 3F.2 review

**Operational readiness BLOCKED. Prospective observation INACTIVE.**
This section supersedes earlier readiness results. No system clock changes,
broker orders, startup registration or activation were performed.

## 30 December 2026, latest operational check

Engineering PASS. The installed interpreter verified the release fingerprint.
The running console still needs a graceful restart to load this build.
The three connected monitor polls at 01:11:12, 01:13:15 and 01:15:08 UTC
returned **14/28, 14/28 and 5/28**. Only EURUSD, GBPJPY, GBPUSD and
USDJPY stayed ready throughout. See [all instruments](results/paper_trading_3f2/instrument_status.csv)
and [individual checks](results/paper_trading_3f2/readiness_observations.csv).

* Windows Time remained disabled and stopped. The median offset was
  +3.604317 seconds. Administrator synchronization is still needed.
  CHFJPY, EURJPY, GBPAUD, USDCHF and XAGUSD failed the final quote check.
* The first two fresh CADJPY downloads ended on different sessions.
  Their common observations matched. Two further downloads with a longer
  lookback matched each other, all 2,096 retained observations and the
  completed December 29 successor. On the original history plus successor,
  the revised December 28 close changed the latest z-score by -0.007263,
  efficiency by -0.000710 and volatility by +0.00004007. No regime or
  crossing changed. The [stability check](results/paper_trading_3f2/cad_verification.json)
  passed. The exact pending digest requires explicit operator approval
  under MT5_REVISION_POLICY.md. No candidate was approved or promoted.
* The working feed flagged [17 additional December 29 revisions](results/paper_trading_3f2/disputed_fields.csv).
  Preserve the original cache and investigate each on independent copies.
  These are observed discrepancies, with cause and resolution unconfirmed.
  Disputed USDCAD and NZDUSD blocked conversions on AUDCAD, AUDNZD, EURNZD,
  GBPNZD, NZDCAD and USDCAD itself. Require fresh stable checks and
  digest-bound decisions before operational use.

The [full suite](results/paper_trading_3f2/full_suite.csv) passed 509 cases
in 1029.42 seconds with two dependency deprecation warnings. After collection,
four additional cases and the overnight follow-up were covered by the
[final focused run](results/paper_trading_3f2/runtime_application_tests.csv),
70 passed including 33 staggered cases. There were 513 distinct pytest cases
across both runs. All 294 corruption cases and 52 browser checks passed.
The retained historical ledger reconciled 439 parents, 163 flips, 1,204
fills and 15,912 valuations, ending at USD 112,109.61805902966. Daily error
was zero. Maximum component discrepancy was USD 1.46e-11. The synthetic
demo matched its restart exactly. See the [release record](results/paper_trading_3f2/acceptance_summary.json).

## 29 December 2026, earlier connected monitor

| UTC | Ready | Remaining blockers |
| --- | ---: | --- |
| 16:42:20 | 20/28 | CADJPY review and seven future quotes |
| 16:44:22 | 26/28 | CADJPY review and XAUUSD future quote |
| 16:46:29 | 22/28 | CADJPY review and future quotes on EURCHF, EURNZD, GBPCHF, GBPJPY and GBPUSD |

15 instruments stayed ready. The installed console supplied the read-only
observations. The financial repair ran on isolated fixtures. See the
[per-symbol table](results/paper_trading_3f2/dec29_instrument_status.csv) and
[all three polls](results/paper_trading_3f2/dec29_readiness_observations.csv).
CADJPY also had an initially future tick in the last two polls.

Windows Time was disabled, stopped and configured for NoSync. Three samples
against time.windows.com showed a median local lag of **3.353394 seconds**.
Follow the administrator procedure below, remeasure and verify the source.
Do not loosen causal checks. The lag is consistent with future-tick failures.
The samples cannot establish the accuracy of every broker timestamp.

Two fresh downloads in separate caches matched the reviewed CADJPY candidate
and its pending digest. December 28 was still the last completed D1 candle.
Neither regime nor eligible crossings changed. [Revision evidence](results/paper_trading_3f2/dec29_cad_verification.json)
shows zero later completed sessions. Repeat the independent comparison
after another D1 completion and require digest-bound review. Nothing was
approved. Require three new fully ready observations after those repairs.

## Consecutive sessions

The baseline consumed the EURUSD window while waiting for XAUUSD.
Manual portfolio completion in the old helper concealed the failing path.
The [two-poll reproduction](results/paper_trading_3f2/before_after.csv)
now executes EURUSD and XAUUSD once each. Two previous assertions required
waiting for the metal. Both now require an opening and still check that
daily valuation has not advanced prematurely.

Each confirmed local predecessor advances that instrument's strategy.
The runtime saves prior holdings and cash before next-date fills. The verifier
rebuilds that boundary from earlier transactions and independently selects
decision marks and FX by local confirmation time. Later closes cannot inform
earlier decisions. Four consecutive sessions had identical fill identities,
terms and daily balances across restarts with zero discrepancy in the
[ledger comparison](results/paper_trading_3f2/opening_reconciliation.csv).

An additional overnight test exposed an overdue liquidation committed
after the bridge read its journal. The verifier detected expected cash
99923.07117413 versus stored boundary cash 99846.14234826001 when the
journal omitted the exit. Rereading the authoritative journal at rollover
preserves that exit through restart and final valuation.

Restart a running installation gracefully with STOP_PAPER_TRADING.cmd,
then double-click START_PAPER_TRADING.cmd and check http://127.0.0.1:8765.
Keep the console inactive. No prospective launch is authorized.

## Earlier 3F.1 review


The 3F.1 review supersedes the 3F counts below. **Operational status
remains BLOCKED. Prospective observation is INACTIVE.** The three connected
monitor polls at 16:17, 16:19 and 16:21 UTC on 29 December 2026 returned
22, 24 and 19 ready. Only 12 symbols stayed ready throughout. All 84
instrument checks passed contract, history warm-up, session and FX checks.
The last poll rejected future ticks for AUDNZD, EURGBP, EURJPY, GBPNZD,
NZDCAD, NZDJPY, USDCAD and XAUUSD. The zero-future acceptance rule and
existing bounded wait remain unchanged. See the
[28-symbol table](results/paper_trading_3f1/instrument_status.csv) and
[observations](results/paper_trading_3f1/readiness_observations.csv).

Two fresh CADJPY downloads reproduced the exact pending digest and the
recorded December 28 revision. The original and prior candidates were
preserved. The latest z-score changed by +0.17841625, efficiency by
+0.00525942 and volatility by +0.0000206253. No regime or eligible crossing
changed. The number of subsequent completed sessions was zero. Preserve
the hold until a successor confirms a later completed candle, then repeat
the comparison and use the digest-bound approval workflow only if all
conditions still hold. See [CADJPY verification](results/paper_trading_3f1/cad_verification.json).

### Windows administrator action

The non-domain PC has Windows Time disabled and stopped, Type NoSync,
NtpClient enabled, and retained peer time.windows.com,0x9. The session
was not elevated. No time setting was changed. Median reference minus
host offset was +3.3439421 seconds initially and +3.3501804 seconds at
recheck. There is no post-repair measurement. Use an administrator
PowerShell on this PC, subject to its local time policy, to re-enable
manual synchronization to that same peer. These commands do not register
the paper application for startup.

```powershell
Set-Service -Name W32Time -StartupType Manual
Start-Service -Name W32Time
w32tm /config /manualpeerlist:"time.windows.com,0x9" /syncfromflags:manual /update
Restart-Service -Name W32Time
w32tm /resync /rediscover
w32tm /query /status
w32tm /stripchart /computer:time.windows.com /samples:3 /dataonly
```

If the service reports no source or the measurements fail, keep the gate
closed. Manual startup may require starting the time service after reboot.
Require three fresh fully ready polls, the clock gate, approved history
and explicit operator authorization. Do not activate as part of repairs.

### Execution repair

The baseline returned awaiting successor for a valid second opening on
the same day. The repaired bridge journals that batch separately and
defers daily completion. Three synthetic batches at 00, 01 and 02 UTC
preserved identical fill digests on restart, posted only one valuation for
the day and reconciled with zero discrepancy. The prior seed day was
already confirmed in this exercise. A separate process was killed after
the second financial commit before acknowledgment. Redelivery retained
both fill identities. See [before and after](results/paper_trading_3f1/before_after.csv),
[reconciliation](results/paper_trading_3f1/opening_reconciliation.csv) and
[release checks](results/paper_trading_3f1/acceptance_summary.json).

Read-only checks used the already-running installed console. Its writer
lock correctly refused a second launch. The repaired financial bridge ran
on disposable simulated accounts only. The operator must restart the
console to load the updated code. Browser regression used a separate
loopback port and synthetic SQLite data. No broker submission path was added.

### 3F.1 validation

Engineering PASS. Full pytest passed 494 tests with two dependency warnings
in 880.90 seconds. The overlapping final focused run passed 104 tests,
including all 16 staggered cases. Two cases were added after collection
of the full suite, covering forced termination of the later writer and
priority of a recovered liquidation over a metal flip. All 294 accounting
corruption cases were detected. The synthetic browser regression passed
52 checks. See [focused results](results/paper_trading_3f1/runtime_application_tests.csv).

The independent verifier reconstructed the retained 3C.4 database without
rerunning strategy research. It matched 439 completed parents, 163 flips,
1204 fills, 15912 valuations, 8871 position marks, no open positions and
USD 112109.61805902966 ending equity. Maximum daily equity error was zero.
Maximum component error was USD 1.4551915228366852e-11. The 70-session
synthetic account also passed with zero discrepancy.
[Historical results](results/paper_trading_3f1/history_verification.json)
and [synthetic results](results/paper_trading_3f1/synthetic_verification.json).

## Archived 3F evidence

29 December 2026. Engineering acceptance passed for the tested Windows
build, synthetic financial path and read-only terminal. Operational status
is BLOCKED. The real prospective database does not exist and no observation
timestamp was set. No Windows service or automatic startup was enabled.

## Start here

Use INSTALL.cmd, then START_PAPER_TRADING.cmd. The dashboard runs at
http://127.0.0.1:8765/ while the launcher is running. See
[PAPER_TRADING_INSTALLATION.md](PAPER_TRADING_INSTALLATION.md),
[PAPER_TRADING_USER_GUIDE.md](PAPER_TRADING_USER_GUIDE.md) and
[PAPER_TRADING_OPERATIONS.md](PAPER_TRADING_OPERATIONS.md).

## Live acceptance

Three independent terminal connections on a disposable copy yielded
26, 27 and 27 ready. NZDCAD recovered after the first connection. The
installed console subsequently reported 26, 23 and 25 ready at 12:32:51,
12:35:03 and 12:37:22 UTC. All three polls connected. Its final poll
found all 28 mapped with valid contracts, indicator histories, complete
sessions and both FX checks. Three instruments remained blocked.

* CADJPY's last completed candle was still 28 December. No subsequent
  completed candle was available. No candidate was promoted or overwritten.
  The previous GBPAUD, USDJPY and XAGUSD approvals remain initialization-only.
* EURJPY and GBPUSD ticks were respectively 3.033 and 3.131 seconds ahead
  of local UTC. Both exceeded the existing bounded wait. Earlier polls
  also rejected GBPJPY, AUDNZD and XAUUSD at different times.
* Windows Time was stopped (0x80070426). Reference offsets were +3.2277386,
  +3.2312112 and +3.2257263 seconds. The clock remained unchanged.

Have a Windows administrator restore a trusted Windows Time source and
synchronize the machine. Recheck offsets. After a later completed CADJPY
session, independently retrieve and compare the exact reviewed revision,
confirm subsequent data, indicator and crossing stability and apply the
digest-bound policy only if authorized. Repeat three stable checks on the
reviewed console feed during an active market. Stop if new disputes arise.
These actions do not authorize prospective activation.

## Test evidence

* Full pytest completed with 477 passes, two plugin deprecation warnings,
  no failures and 1088.88 seconds wall time. All 294 accounting corruption
  cases were detected. The overlapping final targeted run passed 37
  cases, including three collected after the full suite started. The
  targeted tests cover the updated journal, exact history binding,
  staggered openings, failed readiness, recovery and isolated activation.
* The browser and API harness passed 52 checks at 1920 by 1080. The
  [dark](results/paper_trading_3f/screenshots/dark.png) and
  [light](results/paper_trading_3f/screenshots/light.png) images show an
  artificial stress fixture, including a deliberate extreme price move.
  The fixture had 28 symbols, 70 valuations, 4 completed parents, 1 flip,
  10 fills and USD 99979.79199888985 final equity with no open positions.
  The independent verifier and all daily dashboard comparisons had
  zero maximum discrepancy. Analytics and exports attribute a no-flip
  parent's full result to reversal. Regimes use the recorded crossing
  on the preceding local bar when the parent signal index is absent.
* The synthetic launch took 7.126 seconds, browser rendering 0.464 seconds
  and a local state request 0.169 seconds. Resident server memory was
  195.0 MiB. These are single measurements. Broker synchronization takes
  longer and runs independently.
* INSTALL, START, CHECK and STOP ran on Windows. The service stopped cleanly.
  Backup creation, verification and restore to a fresh destination used
  the synthetic account through the same service controls. No real paper
  account was available to back up. The installation accepted the normalized
  release digest. All trading functionality remains simulated.

## Limits

Browser checks use Chromium and isolated financial data. Terminal checks
exercise real read-only data without prospective execution. There has been
no unattended live financial observation or physical power-loss trial.
The two phases are intentionally separate. Cross-instrument confirmation
can delay a session during different holidays and uncertain history can
hold the whole portfolio. Reconciliation cost grows with committed sessions.
The release fingerprint assumes a trusted private host. The Windows clock
diagnostic needs readable English status and reachable network time.
A user with control of the Windows account can change local files.

The [evidence directory](results/paper_trading_3f/) contains the sanitized
checks and build manifest. The release-specific evidence builder takes the
full and targeted JUnit XML files and corruption CSV. It uses the recorded
private monitor and browser outputs. Future reviews must evaluate the holds
again and preserve these original results.

## 3F.4 operational review | 30 December 2026
18 verified, none authorized. No new disputes. W32Time stopped manual,
three 10/28 observations, real rollover pending. Production gate closed.
See [acceptance](PAPER_TRADING_OPERATIONAL_ACCEPTANCE.md) and
[operator review](MT5_REVISION_RESOLUTION_REPORT.md). Observation inactive.

## 3F.4 overnight review | 31 December 2026

**BLOCKED.** All 28 had timely quotes after confirmation at the genuine
rollover. Later history diverged for ten symbols, all traced to 16:24 UTC
on December 30. Three dry polls returned 10/28 on a clone of the console
feed. Seven symbols are clear across both records. No approval was applied.
The clock gate passed during the polls, with a separate Windows stale
sync error to investigate. See [forensic findings](MT5_OVERNIGHT_FORENSICS.md).

## 3F.5 | 31 December 2026

**BLOCKED.** Three isolated in-memory review simulations reached 28/28
before standby. Three final checks of the unapproved console feed clone
returned 10/28, with Windows Time unsynchronized. 28 private review items
remain pending. No new completed-session dispute was established. Two
forming-session warnings were confirmed and corrected upstream before
publication. Continue only after [individual review](MT5_REVISION_MANAGEMENT_3F5.md).

## 3F.5 remediation, December 31
Engineering checks passed across 666 distinct tests. Operational readiness
remains BLOCKED. The original 28 decisions remain pending. Live disposable
checks returned 10/28 three times. Separate LAB playback reached 28/28 three
times. Windows Time failed after standby. No real receipts, promotion,
prospective account or activation. See MT5_OPERATIONAL_REMEDIATION_3F5.md.

## 3F.6 controlled promotion, 2027-01-01
All 28 signed corrections verified and the working feed was atomically
published. Last confirmed D1 is December 30. The next observed broker
opening must confirm December 31. New Year's closure, stale quotes and
unavailable FX preclude operational readiness. The calendar recognizes
the published January 1 closure only after the relevant reopening and a
successor, on the verified feed. See INITIALIZATION_PROMOTION_3F6.md.
Do not start observation or repeat promotion.

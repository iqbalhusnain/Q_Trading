# Strategy C | 3F.1 readiness review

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

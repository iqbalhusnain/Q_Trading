# Strategy C | 3F release assessment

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

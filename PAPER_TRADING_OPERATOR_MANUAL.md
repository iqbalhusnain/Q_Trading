# Windows operator manual | Strategy C

**Leave observation inactive.** The installed program simulates trades.
It cannot place broker orders. An installation, a green screen or an
overnight recording does not authorize starting observation.

## Tonight and tomorrow

1. Keep MT5 connected, the laptop on power and the lid open. Avoid sleep.
   In File Explorer open `D:\github\Q_Trading`. Before bed double-click
   **VALIDATE_MT5_ROLLOVER.cmd** once. Leave the window open. Do not start a
   second copy. The daytime recording was deliberately stopped.
2. The expected December 31 opening is around **05:00 Pakistan time**.
   Symbols can open later, particularly around holidays. Allow at least
   one hour after the **last actual** new opening. If uncertain, keep the
   window running. The recorder normally stops after about 30 hours.
3. After coverage is complete, press Ctrl+C in that recorder window if
   still running. Double-click **ANALYZE_MT5_ROLLOVER.cmd**. This reads the
   most recently written validation recording. Confirm the printed dates
   cover tonight. It reports times in UTC, five hours behind Pakistan.
   A result of "No observed transition" means the recording has no observed
   change for those symbols. Do not clear a warning by deleting a file.
4. Keep the private report alongside the recording. Report any gaps,
   failed clock checks, future quotes, holds, revisions or expired windows.
   Have the recording and the 18 replacement decisions reviewed before any
   migration. Do not use the review activation button during preparation.

The recorder and dashboard are separate programs. The dashboard cannot tell
you whether the recorder is running. The [checklist](PAPER_MONITORING_CHECKLIST.md)
includes an optional read-only recording check.

## Start and check the console

- On first installation only run **INSTALL.cmd**. On this laptop the
  environment is already installed. Never enter broker credentials in a script.
- Open your connected MT5 terminal manually. Do not enable automated trading.
  Double-click **START_PAPER_TRADING.cmd**. Keep its window open.
  If the browser does not appear, visit http://127.0.0.1:8765/.
  Use **CHECK_SYSTEM.cmd** to check the running console. Do not open two.
- Confirm the environment at the top. PAPER_INACTIVE means no observation.
  SYNTHETIC means a test. The displayed USD 100,000 before initialization is
  planned starting capital. Only an authorized observation has a real start
  timestamp. Do not interpret test profits as prospective performance.
- In **System Health** check feed connection, clock, build, heartbeat,
  scheduler and last sync. A connected poll can still have blocked symbols.
  **Market Readiness** lists each symbol, last completed daily candle, quote
  age, contract, indicators, both currency conversions and revision status.
  Use **Refresh data** and wait for the poll to finish. Return to Overview
  for current figures after searching trades or inspecting a chart.
- Require three fresh stable 28/28 checks, a passing operational gate and
  separate authorization. A stale quote, missing conversion, disputed candle,
  clock error, failed backup or accounting mismatch needs investigation.
  Never change an approved candle or use an old quote to obtain a green screen.

## Check Windows time

Open PowerShell and run:

~~~powershell
Get-Service W32Time | Format-List Status,StartType
w32tm /query /status /verbose
w32tm /query /peers
w32tm /stripchart /computer:time.windows.com /samples:10 /dataonly
~~~

Look for Running, a trusted network source, leap 0, valid stratum, a recent
successful sync and zero last sync error. If the last attempt failed, have an
administrator run `w32tm /resync /rediscover` and repeat the checks. If stopped,
first run `Start-Service -Name W32Time` as administrator. If the error persists,
keep observation inactive. A small measured difference alone is insufficient.
Do not change the clock manually or disable a firewall.

## Inspect a simulated trade

**Strategy Signals** shows completed-bar crossings and pending actions.
Classes 0, 1 and 2 mean low, middle and high. A signal is not a fill.
**Open Positions** shows direction, quantity, parent identity and bars
remaining. The initial reversal trades against the extreme. A qualifying
same-direction repeat can close it and open momentum from the confirmed
remaining allocation. Both legs share one parent and the original deadline.
The exit is scheduled after 20 instrument bars. There is no added stop-loss.

Use **Trade History** for entry and exit fills and the combined parent result.
CSV and Excel export all completed parents, even when a search is active.
Keep exports private. **Execution Quality** shows delay, spread, missed
opportunities and incidents. **Overview** and **Portfolio Analytics** show
daily P&L, marked equity, drawdown and exposure. A pending close can leave
a position without a fresh mark. Check the last completed valuation date.

## Travel, shutdown and outages

- Before leaving work, note the last sync, positions, pending actions and
  exits. For an initialized account reconcile and verify a backup. In
  **Settings and Audit**, **Pause entries** blocks new risk while eligible
  exits can still run. It cannot execute exits while the laptop is asleep.
- For a normal stop double-click **STOP_PAPER_TRADING.cmd** and let the
  current poll finish. Closing just the browser leaves the program running.
  Write down the shutdown time. Do not use emergency suspension for travel.
- At home reconnect power, network and MT5. Check Windows time. After sleep
  check the existing service first. After shutdown or restart, start the
  console once. Compare pending actions, positions and balances with your
  notes. Check **Execution Quality** for downtime and overdue exits. There
  are no historical make-up entries. Overdue risk reduction needs a valid
  current observation. Never manually invent a missed fill. Use **Resume**
  only after checks pass and if previously paused.
- After a power failure preserve the private folder. If an existing account
  disappears, verification fails or balances disagree, stop. Do not initialize
  again. Emergency suspension prevents processing and requires explicit
  reconciliation. Ordinary Resume cannot remove it.

## Backup, restore and disputes

With an account and console running, click **Reconcile**, then **Create
backup** or double-click **BACKUP_PAPER_ACCOUNT.cmd**. In **Accounting and
Recovery** choose **Verify inventory**. Check the last verification time,
error and incidents. Backup refusal before an account exists is expected.
Backups are under `%USERPROFILE%\.qtrading\paper-console\backups`.

If recovery is required, preserve the original database, journal files and
backups. Use **Restore newest to separate file** only with a verified backup.
Confirm with `RESTORE COPY`. The restored database is placed in the private
`restored` folder. It does not replace the running account. Verify the copy
independently and obtain an operator decision before any cutover.
See [recovery procedures](PAPER_BACKUP_AND_RESTORE_GUIDE.md).

A candle dispute is separate from account recovery. Keep both versions and
the decision log. Review the exact dated candidate and its fingerprint.
Do not wipe the cache, edit SQLite, approve a changed digest, or rewrite
observations already used in a decision.

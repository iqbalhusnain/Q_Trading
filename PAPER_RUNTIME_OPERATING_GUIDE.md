# Local runtime operating guide

Run from the repository root with project Python dependencies. Leave
automated broker trading disabled. Do not pass credentials. The default
invocation records an inactive status without contacting the terminal.

```powershell
python scripts/paper_runtime.py
$terminal = 'C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe'
$root = "$HOME\.qtrading\3e-monitor"
python scripts/paper_runtime.py --mode DIAGNOSTIC --terminal $terminal --root $root
python scripts/paper_runtime.py --mode DRY_RUN --terminal $terminal --root $root --watch --interval 120
```

The watch loop waits the specified number of seconds after each completed
poll. Ctrl+C stops it. Use the reviewed private working directory. A fresh
empty cache is for diagnosis only and does not convey any prior operator
approval. Never use the retained original or candidate as the working
file. Keep one feed per directory. A second poll writer is rejected.
Do not run a second monitor on the same root.

## Local status

- health.json is replaced atomically and contains the most recent connection
  status and per-symbol diagnostics. monitor.sqlite stores health history
  and observed transitions. feed.sqlite holds private D1 observations.
- The terminal process has no simulated account argument. No mode links
  the live monitor to financial execution. PAPER_ACTIVE raises a permission
  error. Do not bypass it by changing configuration or SQLite fields.
- The simulated event consumer processes open, quote, completed, disconnected,
  weekend, pause, resume, suspend and shutdown events. A stop event ends
  consumption after the current event. A disconnect is durable across restart.
  Its next opening expires risk increases. The event producer must also mark
  known offline openings explicitly, including delayed starts.
- Use Runtime.control with pause or resume for eligible future actions.
  Suspension is persistent and cannot be cleared by resume. Runtime with
  a dedicated backup_root publishes verified online backups after successful
  daily reconciliation. Without a backup root no automatic snapshots are
  written. Never mix backup directories across accounts.
- Inspect an isolated completed or interrupted exercise with the commands
  below. Use a new directory for each exercise.

```powershell
$work = Join-Path $env:TEMP ("paper-lab-" + [guid]::NewGuid())
python scripts/exercise_paper_runtime.py $work
python scripts/check_paper_recovery.py --db "$work\continued.db" --account-run-id runtime_lab
python scripts/check_paper_account.py --db "$work\continued.db" --account-run-id runtime_lab
```

The exercise deliberately restores an intermediate backup into continued.db.
The original lab.db remains at the opening checkpoint. Local reporting is
available through qtrading.paper.runtime.report.snapshot(path). This returns
status, signal history, pending actions, positions, completed parents, account
state, daily returns, exposures, drawdown, timing, missed actions, incidents,
reconciliation, backup and heartbeat. Treat these reports as private.

## Recovery

Restart the event consumer on the same isolated database after process death.
It revalidates SQLite, reconstructs local buffers and ignores acknowledged
event duplicates. Do not supply historical ticks to replace missed entries.
A failed transaction requires closing and reopening the consumer. A durable
RECOVERY_REQUIRED event requires operator investigation. Preserve the original
file and sidecars. Follow PAPER_BACKUP_AND_RESTORE_GUIDE.md to restore into
a distinct path. Never override a quarantine by editing the account.

## Pending operator work

Windows Time remained stopped. Have an administrator restore trusted clock
synchronization and recheck UTC offsets. Do not change timestamp validation.
CADJPY still requires a later completed session and review of the exact
candidate under MT5_REVISION_POLICY.md. The December 9 approvals are scoped
to pre-activation initialization. Retain the reviewed databases unchanged.
The separate private 3e-approved.sqlite contains those three approvals.
No approval, dry run or successful exercise starts prospective observation.

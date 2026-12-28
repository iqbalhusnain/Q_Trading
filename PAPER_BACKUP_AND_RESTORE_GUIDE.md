# Paper account backup and restore

Run from the repository root with the project Python environment on a
local NTFS volume. Use a dedicated private backup directory. The historical
run ID is history_c. For the completed synthetic demo use run1.

## Snapshot and inspect

```powershell
python scripts/check_paper_recovery.py --db D:\paper\history.db --account-run-id history_c
python scripts/backup_paper_account.py --db D:\paper\history.db --account-run-id history_c --directory D:\paper\archives --retention 7 4 3
```

An active writer may continue. SQLite online backup reads a consistent
committed snapshot including WAL content. Staging directories beginning
with .partial- have no recovery authority. Publication renames a verified
directory containing account.db and manifest.json. The manifest includes
UTC, UUID, SHA-256, strategy and protocol versions, schema, balances,
checkpoint digest and reconstruction results. Keep both files together.

Retention keeps the newest verified backup and the union of the newest
representatives of seven observed UTC days, four ISO weeks and three
months by default. Even zero limits preserve the latest verified copy.
Keep independent protected copies off the working volume. Checksums detect
accidental changes. They cannot authenticate a maliciously replaced pair.

## Recovery procedure

1. Stop the writer. Preserve the original database, WAL, SHM, writer files,
   inputs and diagnostic output. Never remove a lock to force takeover.
   Use the recovery checker first. RECOVERY_REQUIRED blocks continuation.
2. For a healthy interrupted account use the original immutable data and
   --resume. Missing or stale JSON does not change the SQLite boundary.
3. For a damaged account select a verified snapshot directory and use a
   fresh destination on a filesystem supporting hard links.

```powershell
python scripts/restore_paper_account.py --backup D:\paper\archives\paper-REPLACE_WITH_PUBLISHED_NAME --account-run-id history_c --db D:\paper\isolated.db
python scripts/check_paper_recovery.py --db D:\paper\isolated.db --account-run-id history_c
python scripts/replay_paper_account.py --db D:\paper\isolated.db --resume
python scripts/check_paper_account.py --db D:\paper\isolated.db --account-run-id history_c
```

Omit --db on restore for an isolated name beside the snapshot directory.
Existing files and SQLite sidecars block restoration. Compare the run ID,
environment, last session and balances against the operator record before
continuation. Stop on any discrepancy. Never redirect another service
automatically. A missing journal, an old unsealed compact checkpoint or an
unexplained pending order requires investigation or an earlier verified
backup. The full accounting checker expects completed histories.

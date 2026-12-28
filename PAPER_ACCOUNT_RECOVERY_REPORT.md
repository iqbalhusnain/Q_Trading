# Account recovery verification for 3C.5

Baseline 17a70ce. The frozen Strategy C rules were unchanged.

## Audit and corrections

SQLite WAL, foreign keys and FULL synchronous writes were already enabled.
Historical sessions enclosed order staging, confirmations, accounting,
strategy changes, input journal and valuation in a single transaction.
The isolated flip close has its own commit. Savepoint release inside either
boundary does not make writes durable independently.

Resume previously trusted an external progress file, checked only the last
date and could initialize an absent source. Replay now acquires an exclusive
companion SQLite transaction, independently checks the committed prefix,
compares supplied observations and rebuilds from the session journal.
A digest protects compact state and flip intent. A new account registers its
run and initial balances atomically. Duplicate initialization is rejected.
Order staging propagates errors except for matching repeated identities.

Heartbeat expiry alone used to permit takeover. The OS lock now survives
a paused process and releases on death. Connection-local triggers fence
writes after ownership loss. This assumes cooperating clients on one local
filesystem with one canonical database path. Raw SQL tools can bypass the
application. Keep them read-only.

The missing-sleeve regression initially completed after deliberately losing
the sleeve following reversal closure. A momentum opening now requires
the open parent sleeve. The test proves rollback to the prior verified day.

## Evidence and reproduction

Use private fresh directories. The first command runs the synthetic matrix.
The second stops after three kills and 14900 committed historical sessions.
The third snapshots, restores, continues both databases and compares each
with the retained uninterrupted 3C.4 database.

```powershell
python scripts/exercise_recovery.py $matrix
python scripts/exercise_recovery.py $work --historical
python scripts/reconcile_recovery.py $work --reference $original
python scripts/demo_paper_portfolio.py --work-dir "$work/postfix" --output-dir "$work/postfix/out"
$env:PAPER_VERIFIER_DB_DIR="$work/postfix"
$env:PAPER_CORRUPTION_CSV="$work/corruption.csv"
python -m pytest -q --junitxml="$work/full.xml"
python scripts/reconcile_recovery.py $work --matrix $matrix
```

The supervisor waits for a flushed notification with the child blocked on
stdin, then kills the worker. A nonzero child code is expected. The synthetic
fixture uses three instruments with 775 sessions and 16 fills. Each trial
starts from an online snapshot of the 601-session warm-up. The partial
commit notification records the last completed bar, before the next batch.
The backup barrier runs in the SQLite backup progress callback.

The initial historical probe stopped because partial-session verification
expected closing FX data before close. The corrected verifier uses prior
observations and the complete three-kill sequence was repeated. Shared-open,
liquidation and momentum probes were repeated with tighter barriers. The
matrix contains the final measurements. Historical momentum termination
was at staging. Synthetic momentum termination was after fill insertion.

## Boundaries

These tests establish Windows process-death behavior only. They do not
establish physical power-loss, disk-controller durability, network filesystem
locking, malicious tamper resistance or recovery of every possible WAL tear.
A malformed WAL header was tested. There is no destructive repair.
Routine recovery supports audited frozen accounts and verified empty
initialization. Arbitrary legacy synthetic unit fixtures outside a journal
boundary are excluded. See PAPER_BACKUP_AND_RESTORE_GUIDE.md and
docs/PAPER_RECOVERY_PROTOCOL_3C5.md.

## Measured results - PASS

406 pytest cases passed with two dependency warnings. The original 294
corruption probes, 18 recovery corruption probes, four writer tests, ten
backup checks and 18 crash barriers passed. These counts overlap.
The synthetic demo finished at USD 98493.38390037818 with zero daily error.

Both historical continuations matched the original 18 deterministic tables.
28 instruments, 439 parents (163 flipped), 1204 fills, zero skipped fills,
15912 days, 8871 marks, no open positions. Ending USD 112109.61805902966.
Maximum independent error USD 1.46e-11 and daily equity error zero.
Backup at 2023-09-12 took 45.33 seconds for 102899712 bytes. Restore took
59.25 seconds. Primary replay worker times including killed attempts and
continuation totaled 1005.96 seconds. Restored continuation took 164.72
seconds. Peak replay working set was 400662528 bytes. Independent verification
took 38.26 and 42.11 seconds respectively. See results/paper_trading_3c5.

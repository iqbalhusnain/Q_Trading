# Operating the local paper console

## Boundaries

The process binds only to 127.0.0.1:8765. Keep the machine and user profile
private. Do not expose this service via port forwarding or a reverse proxy.
The UI requires a matching host and origin, a rotating single-use header and
a bounded request body for mutations. This defends against browser request
forgery and replay. It is not a security boundary against other programs
running as the same Windows user. The settings screen can request simulated
observation only. The MT5 adapter has no broker trade interface.

The default installation is inactive. Applications started with --lab use
sample.db in a separate disposable directory and never start the MT5 worker.
The 3E standalone monitor still rejects direct PAPER_ACTIVE selection.
The 3F console alone coordinates the gate and monitor. It never takes a real
account identifier or password.

## Data and execution

* feed.sqlite stores private completed D1 observations, revision decisions
  and broker opening witnesses. A later instrument-local opening confirms
  the preceding candle. Never edit a candle or delete a disputed row.
* monitor.sqlite records health and the symbol/opening journal. Observation
  is independent of validation. A blocked opening may validate later.
  A superseded opportunity expires. The initial witness is a baseline,
  not an instruction to enter a historical trade. Delivery acknowledgments
  follow the financial commit. The monitor may show them one poll later.
* The account database paper.db is authoritative. Its runtime_open records
  and session_inputs determine the next step after an interruption.
  Reopening restores strategy state and holding counters. If the account
  committed before the monitor recorded its acknowledgment, redelivery
  reads the committed opening. No second opening is inserted.
* The financial consumer uses StrategyCInstrument, JournalCoordinator
  (the persistent PortfolioCoordinator), PortfolioAccount and the independent
  verifier. Each distinct opening instant gets a separate batch. Orders with the
  same scheduled instant share one post-exit snapshot. The next batch
  sees the preceding committed holdings, cash and remaining capacity. The D1 opening bid is a reference.
  A separate read obtains eligible bid/ask quotes after the decision.
  The financial date is the opening's UTC date. The canonical daily mark
  label remains 23:59:59 UTC. Confirmation, observation and execution have
  their own timestamps, including fills crossing UTC midnight.
* Session tracking uses only the participating instruments. A missing
  successor for an already opened instrument delays finalizing the batch.
  Unknown or disputed source history can hold the entire consumer.
  Different holidays can therefore delay dependent processing. There is
  no synthetic holiday candle. Closed missed sessions can restore history
  without entry quotes. A known outage blocks new entries. A fresh
  eligible quote can close an overdue position. An elapsed opening window
  of 300 seconds also suppresses new risk for that opening instant.
  It does not expire other instruments' later opening windows. Do not restart to chase a fill.
* The polling loop waits 60 seconds after the preceding synchronization.
  Actual intervals include terminal latency, history inspection, causal
  waits and verification. The first observable quote is the first valid
  sample obtained by the financial consumer, not every market tick.
* health.json is an atomic report. controls.json retains operator holds.
  console.log rotates locally. Logs, databases, restored copies and backups
  must stay outside Git.

## Staggered openings and restart (3F.2)

The first eligible group creates runtime_open. The first open time alone
does not consume the date. Further disjoint instruments can join that
financial date while earlier candles are still forming. The account stores
the initial symbols, the union of local opens and ordered follow-up batches.
A follow-up can be a new group or a retry of an existing overdue exit.
An executable overdue liquidation is retried before sizing a newly arrived
group. No second trade engine or alternate set of balances is involved.

On each poll the bridge excludes the symbol/date pairs already committed.
If the worker died after a commit, the next poll can repair the missing
monitor acknowledgment from runtime_open. Orders and fills, including their
identities, remain untouched. The verifier checks each group's previous
marks, causal FX, timing, allocation and remaining gross capacity in commit
order. Unfilled cap rejections are reported as missed actions.

A confirmed predecessor advances its own strategy exactly once. At a
staggered rollover the account freezes the preceding date's cash, realized
P&L and holdings before the first next-date fill. Row 1 in runtime_open
tracks the open date. Higher keys hold earlier unvalued dates, local
confirmation times and completed-bar deltas. Restart reads both sets.
The latest verified daily equity may lag the current fill ledger. Dates
publish in order once every participant has confirmed its close. A later
fill cannot change an earlier date's cash, positions or exposure.

A still-forming metal candle does not block a new FX session. Decision
marks and conversions use the most recent permitted confirmed observation
available at decision time. Missing required FX, a missing local predecessor,
invalid marks or disputed history must never be replaced by an opening
reference or a future close. Investigate missing data and reconcile before
resuming following a financial error. The execution window still expires
on schedule. Never backdate a fill.

If a console is running during an update, stop it gracefully before
relaunching. The 3F.2 build is checked against the evidence manifest under
results/paper_trading_3f2. Do not change that file to waive a failed gate.

## Gate and change control

Before any future activation require separate operator authorization.
There is no unattended first activation. The gate needs three connected,
ordered samples with the same approved histories and mappings, all 28
symbols ready, causal quotes, FX, indicators and complete sessions. The
last sample must be less than 60 seconds old and the first less than
600 seconds old. The four previously disputed histories need digest-bound
approval. The clock check requires a synchronized English-language Windows
Time status and three successful reference measurements below one second
in absolute offset. Localized output or an unreachable time source can
block this check.

The release summary binds successful tests to a normalized source digest.
Changes to code or pinned configuration require a fresh validation record.
This digest detects changes and is not a cryptographic signature of origin.
The console also checks emergency and pause flags and requests a typed
confirmation. A new staging database is initialized from completed history
only, independently verified, backed up online, checked flat at USD 100,000
and checked again for eligibility. It publishes to an unused destination
only after recording an immutable UTC start and verifying the activation.
A subsequent launch of an already activated account restores its existing
authorization and controls. It does not reset or start a new account.

## Incidents and recovery

1. If market data are suspect, pause entries. Check the reported symbols,
   timestamps, FX sources and revision decisions. If accounting is suspect,
   use emergency suspension and stop the console. Do not resume through an
   unresolved incident or manually edit flags, timestamps or SQLite tables.
2. Run independent reconciliation from the console when the account is
   accessible. Failed verification persists suspension. Preserve the
   complete database, WAL, shared-memory file and logs. Do not delete a
   live WAL or copy only the main database as a backup.
3. For a healthy account create a verified backup using the console or
   BACKUP_PAPER_ACCOUNT.cmd while the server is running. The runtime also
   backs up after completed daily verification. Check inventory before
   use. Retention follows the 3C.5 backup policy.
4. Restore newest requires typing RESTORE COPY. The result is an independently
   verified new file in restored. Nothing replaces the current account.
   To select another backup or investigate an unavailable source, follow
   PAPER_BACKUP_AND_RESTORE_GUIDE.md. Keep the original under review.
   Replacing a production account is intentionally outside the UI.
5. Do not grant a disputed history approval via a database editor. Follow
   MT5_REVISION_POLICY.md on a separate candidate. Preserve prior versions
   and ensure the console's private working cache is the reviewed version
   before requesting another gate check.

# Q_Trading

Historical research is closed. Strategies A and B are archived. Only frozen
Strategy C qualifies for prospective paper observation. Synthetic runs do not
start observation. This requires 3F readiness and an explicit operator start.

## Before working

- Check `git status -sb`, recent history and the latest entry in
  `PAPER_TRADING_PROGRESS.md`. Earlier continuation notes are historical.
- Read `docs/PAPER_TRADING_PROTOCOL_V1.md`, `FINAL_PORTFOLIO_DECISION.md`,
  `PAPER_STRATEGY_ENGINE_SPEC.md`, `PAPER_STRATEGY_PARITY_REPORT.md` and
  `PAPER_COORDINATOR_REPAIR_REPORT.md`. Inspect `src/qtrading/paper/` and
  relevant tests before editing.
- Complete only the assigned milestone. The roadmap after 3C.2B.5 is 3C.3
  independent SQLite accounting verification, 3C.4 persistent historical replay,
  3C.5 recovery and backup, 3D read-only MT5 data, 3E paper runtime and
  reconciliation, then 3F dashboard, Windows launchers and readiness.

## Invariants

- Paper only. Never submit broker orders, including demo orders, or modify
  broker positions. Never upload private historical data, credentials or secrets.
- Never optimize or change frozen signals, parameters, timing, universe,
  allocation, leverage, FX or cost rules. Use completed D1 bars and causal
  observations. Preserve restart idempotency and atomic SQLite accounting.
- Require timestamped existing-position marks for allocations. Incomplete
  valuation blocks new risk while valid liquidations remain possible.

## Verification and delivery

- Reproduce defects first. Add regressions using production functions in
  integration tests. Never weaken assertions or hide failures.
- Run targeted tests and `python -m pytest -q`. For portfolio changes run
  `python scripts/demo_paper_portfolio.py --work-dir <fresh-directory> --output-dir <fresh-output-directory>`.
  Use disposable paths because the demo recreates databases.
- Check the synthetic baseline of 5 instruments, 12 parents, 26 fills, 860
  daily rows, 240 marks and USD 98493.38390037818 ending equity. Compare
  daily equity and restart identities as well as totals.
- Update `PAPER_TRADING_PROGRESS.md` with evidence, limitations and next scope.
  Preserve unrelated files and uncommitted changes. Stage explicit paths,
  review the staged diff, commit verified work descriptively and push to
  `origin/main`. Report genuine failures and verify the remote commit.

## Verified scope after 3C.5

3C accounting infrastructure passed through recovery and restore. Read
PAPER_ACCOUNT_RECOVERY_REPORT.md and PAPER_BACKUP_AND_RESTORE_GUIDE.md
before changing persistence. Preserve the process-held writer guard, SQLite
journal authority and independent checks. Use fresh disposable destinations
and keep snapshots, databases and raw inputs private. Record phase checkpoints
in PAPER_TRADING_PROGRESS.md. Next scope is 3D read-only data only when assigned.

## 3D read-only boundary
Read MT5_READ_ONLY_ADAPTER_SPEC.md and MT5_MARKET_DATA_AUDIT.md before
market-data changes. Keep the fixed read-only allowlist, independent private
cache and strict future quote and revision gates. Never commit broker
observations or account details. Engineering passed but terminal readiness
failed. Do not start 3E or activate observation without separate direction.

## 3D.1 safety and holds
Consult MT5_READINESS_RESOLUTION.md and MT5_REVISION_POLICY.md. Keep
the original market cache, repeat retrievals and working copies separate.
Do not promote any disputed candidate without explicit operator approval.
Use the current session witness and independent FX checks. Do not relax
the zero future acceptance rule or alter Windows time automatically.
The last live series was 24/28 stable. No 3E or prospective activation.

## 3E runtime boundary
Read PAPER_RUNTIME_SPEC.md, PAPER_RUNTIME_OPERATING_GUIDE.md and
PAPER_RUNTIME_SAFETY_REPORT.md before runtime work. Keep the read-only
monitor separate from synthetic execution. Never activate PAPER_ACTIVE.
CADJPY remains under revision review. Revalidate before any approval.
3F requires a separate assignment and observation requires explicit consent.

## 3F local application
The 3F task supersedes the older standalone monitor milestone. Read
FINAL_PAPER_TRADING_READINESS.md, PAPER_TRADING_OPERATIONS.md and the
installation and user guides. Keep PAPER_INACTIVE as the initial state.
Do not start observation without a fresh verified gate and explicit consent.
The clock and CADJPY review remain external holds. Do not change Windows
time, invent approvals or change frozen trading policy to clear them.
The private console directory is under the user's .qtrading directory.
Do not commit working copies, SQLite sidecars, live screenshots, logs or
local configuration. Only exercise activation with disposable mock data.
Run tests/test_application.py, tests/test_paper_runtime.py and full pytest.
Use scripts/test_console_browser_3f.py with an isolated runtime_lab database
and an unused port 8765. Never run it on the prospective file. The 3F
evidence script is release-specific. Review actual results and clock and
terminal checks before creating a new release manifest. Never hand-edit
a build digest to force eligibility.

## 3F.1 handoff
Keep separate local opening batches on the same unvalued account date.
Use tests/test_staggered_runtime.py alongside the runtime and application
tests. Run browser acceptance with PAPER_LAB_PORT=18765 on a free port
when the installed console is in use. Preserve 3F evidence. The release
fingerprint now uses results/paper_trading_3f1/acceptance_summary.json.
Check FINAL_PAPER_TRADING_READINESS.md before any further operations.
Do not clear revision or clock holds by editing the release record.

## 3F.2 handoff
The active release fingerprint uses results/paper_trading_3f2/acceptance_summary.json.
Preserve earlier evidence. Keep instrument confirmation independent of
portfolio valuation. Test consecutive polls without manually completing
the preceding date, including rollover after an overdue exit. Restore both
the current and deferred runtime_open records. Do not approve CADJPY without
a subsequent completed session and digest-bound review. See the latest
FINAL_PAPER_TRADING_READINESS.md and keep observation inactive.

## 3F.3 handoff
The active fingerprint uses results/paper_trading_3f3/acceptance_summary.json.
Read MT5_REVISION_ROOT_CAUSE_REPORT.md, MT5_CANDLE_FINALIZATION_SPEC.md
and MT5_REVISION_OPERATIONAL_GUIDE.md. Preserve the private evidence and
all pending approvals. Never promote a candidate or clear a journal to
pass readiness. Include tests/test_mt5_finalization.py in market-data checks.
Do not treat a successor alone or an accurate stripchart as sufficient.

## 3F.4 overnight handoff
Read MT5_OVERNIGHT_FORENSICS.md before assessing initialization.
The current build evidence is results/paper_trading_3f4_overnight/acceptance_summary.json.
Include tests/test_overnight_forensics.py. Keep the 18 older reviews separate
from nine spread disputes and the GBPCHF minute/volume exception on December 30.
Do not promote a feed solely on the console count or treat a price-series
digest as approval of a changed volume witness. No approvals or activation.

## 3F.5 remediation
The tested release record is results/paper_trading_3f5_remediation/acceptance_summary.json.
Keep the operator key, receipts and evidence private. Never issue real
approvals in a test. See MT5_OPERATIONAL_REMEDIATION_3F5.md. Recheck the
verbose Windows Time error after wake. Never erase feed conflicts or
interpret simulated gate success as authorization.

## 3F.6 controlled promotion
The signed initialization feed has been installed. See
INITIALIZATION_PROMOTION_3F6.md. Do not republish, replay approvals or
discard private rollback evidence. The current installed release record is
results/paper_trading_3f6/acceptance_summary.json. Closed-market diagnostic
observations cannot authorize activation. Preserve the successor and
clock gates. Independently confirm three fresh operational samples before
any separately authorized start. No prospective account was created.

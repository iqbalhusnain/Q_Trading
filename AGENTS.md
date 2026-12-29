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

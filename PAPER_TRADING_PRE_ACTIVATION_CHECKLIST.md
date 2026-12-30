# Before prospective observation

**Hold as of December 30, 2026.** Use this list with the
[Windows manual](PAPER_TRADING_OPERATOR_MANUAL.md). It does not grant
approval. Mark items complete only against dated evidence.

## What has already been established

| Scope | Evidence | Current boundary |
|---|---|---|
| 3A frozen strategy and timing | [Protocol](docs/PAPER_TRADING_PROTOCOL_V1.md) and [decision](FINAL_PORTFOLIO_DECISION.md) | Research closed. Only Strategy C, 28 symbols, USD 100,000 flat. |
| 3B and 3B.1 signals and lifecycle | [Engine parity](PAPER_STRATEGY_PARITY_REPORT.md), current regression checks | Historical parity accepted. Future fills must use observable quotes. |
| 3C.1–3C.2B.5 persistence and coordination | [Coordinator repairs](PAPER_COORDINATOR_REPAIR_REPORT.md) and [account specification](PAPER_ACCOUNT_SPEC.md) | Cash, positions, FX, sleeve and allocation checks retained. |
| 3C.3 independent verification | [Reconciliation](PAPER_ACCOUNT_RECONCILIATION.md) | Independent reconstruction and corruption matrix. |
| 3C.4 historical replay | [Frozen acceptance](results/paper_trading_3c4/acceptance_summary.json) | Benchmark preserved. No research replay or optimization needed. |
| 3C.5 recovery | [Crash evidence](PAPER_ACCOUNT_RECOVERY_REPORT.md) | Process termination, backup and restore tested. No hardware power-loss claim. |
| 3D and 3D.1 feed | [Adapter](MT5_READ_ONLY_ADAPTER_SPEC.md) and [policy](MT5_REVISION_POLICY.md) | Read-only terminal integration. Technical mapping alone cannot clear a dispute. |
| 3E financial runtime | [Runtime](PAPER_RUNTIME_SPEC.md) | Synthetic chronology, timing, independent checks and recovery exercised. |
| 3F application | [Browser and accounting rehearsal](PAPER_TRADING_REHEARSAL_REPORT.md) | Installed backend tested in synthetic mode. No prospective positions. |
| 3F.1 and 3F.2 staggered sessions | [Release evidence](results/paper_trading_3f2/acceptance_summary.json) | Local successor, restart, overdue risk reduction and batch ordering tests. |
| 3F.3 candle repair | [Root cause](MT5_REVISION_ROOT_CAUSE_REPORT.md) and [finalization](MT5_CANDLE_FINALIZATION_SPEC.md) | Offline evidence supports rejection of partial predecessor snapshots. Actual overnight timing still unknown. |
| 3F.4 review | [Candidate evidence](MT5_REVISION_RESOLUTION_REPORT.md) | 18 pending individual decisions. Three 28/28 observations only in isolated simulation. |

## Evidence still needed, in order

### External conditions

- [ ] Leave the laptop awake and powered. Use the manually connected terminal.
- [ ] Confirm W32Time running automatic, valid source, leap 0, valid stratum,
  recent good sync and no outstanding stale-time error. Recheck the actual
  dashboard clock gate. Verify service persistence at the next normal restart.
  Do not restart just for this check during overnight recording.
- [ ] Verify installed build still qualifies. Check no competing writer.

### Real rollover

- [ ] Start **VALIDATE_MT5_ROLLOVER.cmd** only once tonight. After the last
  successor plus an hour, finish the recording and run **ANALYZE_MT5_ROLLOVER.cmd**.
- [ ] Verify observed boundaries and first successors separately for 28
  symbols. Review gaps, clock, disconnects and any earlier failed attempts.
  A closed market without a successor cannot provide transition evidence.
- [ ] Require one matching final journal entry and accepted row, D1 agreement,
  minute corroboration, stable repeats and no unexplained corrections.
- [ ] Check timing from the broker opening, including poll and validation
  time. A valid quote must be requested after confirmation. A sample at or
  beyond 300 seconds cannot demonstrate an eligible new entry. A recording
  is diagnostic evidence, never an instruction to fill.
- [ ] Repeat two fresh overlapping history retrievals. Verify terminal feed,
  contracts, evidence for all 18 dates, subsequent completed sessions, ten
  controls, prior approved prefixes and both FX paths. Recompute indicators
  and decision impact on any new data. Investigate all differences.

### Individual decisions and controlled promotion

- [ ] Preserve original and candidate stores. Review the private table at
  `%USERPROFILE%\.qtrading\review-3f4\approval-checkpoint-20261230.csv`.
  Verify the full private manifest against the fingerprint in the resolution
  report. Do not treat a digest for a shorter prefix as binding a longer one.
- [ ] Obtain an explicit reference for each symbol, date and unchanged digest.
  Preflight the decision file with the installed Python and
  `validation\review_3f4.py --check PATH_TO_LIST`. This writes no approval.
- [ ] Only after authorization stop the console, verify locks and create
  consistent online backups. Stage individually recorded decisions in an
  isolated clone. Verify all 18 and all earlier decisions after reopening.
  Keep the disabled original available for rollback. Never deploy a partial
  stage or any rehearsal file. See the [rollback procedure](MT5_REVISION_RESOLUTION_REPORT.md).

### Final production checks

- [ ] Use a distinct working copy of reviewed initialization history. Check
  SQLite integrity, app version, compatible contracts, completed session
  keys, causal quotes, warm indicators, revision status and both FX checks.
- [ ] Obtain three consecutive fresh connected 28/28 observations during an
  active market. Require identical symbol, broker and history fingerprints,
  increasing receipt times, first observation under 600 seconds old, latest
  under 60 seconds old and every quote aged 0 to 300 seconds at observation.
  Recheck clock, build and controls. Require the actual production gate.
- [ ] Verify backup and reconciliation capability, exclusive writer and no
  prior prospective data. No automatic start. Initial financial verification,
  zero positions, USD 100,000, verified initialization backup and immutable
  start belong to the separately authorized activation transaction.
- [ ] Stop for explicit prospective authorization. Never send broker orders.

## Open issues and optional improvements

No unresolved code failure was reproduced in the tested financial paths.
The latest Windows resync error and unobserved rollover are independent
holds. Operator decisions and production validation are also pending.
Physical lid closure, destructive power loss, a fresh machine installation
and actual activation were not performed. More convenient recorder status
display would be optional. The standalone report already provides a check.

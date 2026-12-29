# 3E runtime safety report

## Terminal boundary

Three stability checks and a separate connected monitor poll on 29 December
2026 found 27 ready instruments. CADJPY needs a completed session following
28 December and a fresh comparison before any decision. The three approved
9 December replacements matched reviewed candidates and fresh retrievals,
including 15 subsequent observations, with zero regime or eligible crossing
changes. Approval applies to initialization only on a separate private copy.
The original and previous candidate databases were preserved. A disputed
conversion observation blocks the affected FX path.

Windows Time was stopped (0x80070426). Read-only reference samples indicated
the host lagged by 2.8850, 2.8796 and 2.8794 seconds. Synchronize the clock
manually and repeat the checks before reliance on execution timestamps.
No time setting or tolerance was changed.

DRY_RUN polled the market cache only. The financial consumer accepts isolated
test accounts only. PAPER_ACTIVE is refused. No real account was initialized,
no historical economic state was imported into a prospective account and no
broker trading interface was added. Adapter restrictions and mock traps test
the code paths. A SQLite ledger cannot independently prove the absence of
external broker activity by other processes.

## Accounting evidence

The 70-session fixture uses artificial price movements and an isolated USD
100000 account. It exercises a restored backup, delayed quotes and repeat
delivery. The runtime tests also terminate a worker after opening commit.
See results/paper_trading_3e for timing, misses, daily independent checks
and resource measurements. These tests do not simulate physical power loss.

The extended verifier also passed on the retained historical database with
439 completed parents, 1204 fills, 15912 valuations, 8871 marks, zero open
positions and USD 112109.61805902966 ending equity. Maximum daily equity
error was zero and maximum component error was USD 1.46e-11 rounded.

## Limits

No unattended live financial session was exercised. The event producer must
supply accurate outage and observation evidence. A future activation review
must validate that handoff, clock health, session boundaries, backup storage
and growing reconciliation cost. The monitor and financial exercise remain
separate. The activation gate remains closed regardless of readiness counts.

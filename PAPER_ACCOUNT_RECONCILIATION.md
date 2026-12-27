# Independent SQLite accounting reconciliation

Reviewed baseline `535838979cdcfb287d180524c506c9b8b7be33e0`. The inputs are
deterministic synthetic observations. The frozen Strategy C engine, economic
thresholds and historical results were left unchanged.

## Defects reproduced on the baseline

| Probe | Before repair | Verified behavior |
|---|---|---|
| Valid mark time with instrument observation in 2099 | New allocation accepted | Conflicting aliases reject allocation. Equivalent offsets pass. |
| Same opening event after a missing timestamp is corrected | Duplicate delivery suppressed the retry | Public retry executes once, including after reopen and restore. |
| Delete cash ledger | Comparison passed | Record count mismatch and missing cash event |
| Delete positions | Comparison passed | Record count mismatch and missing final position |
| Delete processed events | Comparison passed | Record count mismatch and missing fill event |
| Alter fill FX source price | Comparison passed | Field mismatch and source-price reconciliation failure |

The retry test starts from a canonical strategy intent. Every delivery uses
`on_open` and `process_pending`. It also checks duplicate delivery while queued,
after execution, and after reopening the completed account. No coordinator
action is manually reinserted.

## Financial results

Both uninterrupted and restart runs used the production coordinator. The
standalone replay reads raw session observations and pre-execution intents.
It derives each expected quantity, cash movement and liquidation value, then
compares the resulting ledger to SQLite. See [the account specification](PAPER_ACCOUNT_SPEC.md)
for the exact ordering, arithmetic, audit contract and scope.

| Metric | Reconstructed result |
|---|---:|
| Opening equity, USD | 100000 |
| Instruments | 5 |
| Completed parents | 12 |
| Fills | 26 |
| Daily observations | 860 |
| Sessions without fills | 847 |
| Position marks | 240 |
| Ending open positions | 0 |
| Realized P&L, USD | -1506.6160996218039 |
| Ending cash and equity, USD | 98493.38390037818 |
| Peak equity, USD | 100012.36775945582 |
| Maximum drawdown, USD | 48003.48214802083 |
| Maximum daily equity error, USD | 0 |
| Maximum accounting difference, USD | 1.8189894035458565e-12 |
| Acceptance tolerance, USD | 0.000001 |

The large synthetic drawdown comes from the deliberate exposure-cap scenario.
It is a test condition, not an estimate of future risk. The action at bar 611
was rejected with no remaining capacity. The XAUUSD reversal realized
-43.68043722069008 USD. The original allocation of 3562.9866564504373 USD
plus this realized result funded the momentum leg. Its exit realized
201.01343928696087 USD. The final XAUUSD parent total was 157.3330020662708 USD.

A separate temporary run stopped after 635 completed sessions, immediately
after the flip session. The verifier reconstructed 12 fills, 106 marks,
four open positions and equity of 99611.71168069929 USD. Maximum daily
equity error was zero. This extra check exercised the non-flat final state.

## Corruption and restart evidence

The test harness used SQLite backup to make a new database for every mutation.
It launched the actual standalone CLI 294 times. All 294 returned nonzero and
identified the discrepancy. There were 293 failures and one UNVERIFIABLE
result for deletion of all raw session evidence. SQLite maps bound NaN to
NULL. The suite submits NaN and explicit NULL separately and also exercises
infinity. It changes source quotes and FX data with recomputed checksums to
exercise the financial checks independently of checksum validation.

The test matrix covers individual record and whole-table deletions for all
14 populated account and input tables, typed financial columns, JSON fields,
execution identity, conflicting events, parent relationships, strategy state
and timing. Restart comparison also checks initially empty accounting tables.
Duplicate delivery and the interruption between confirmed flip legs produced
identical deterministic records and zero monetary discrepancy.

## Reproduction in PowerShell

Use a fresh temporary directory. The following generates both databases,
runs the CLI, runs the tests using those databases, then derives acceptance
from the demo, independent replay, mutation results and pytest XML.

```powershell
$work = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
$out = "results/paper_trading_3c3"
python scripts/demo_paper_portfolio.py --work-dir $work --output-dir "$work/out"
python scripts/check_paper_account.py --db "$work/uninterrupted.db" --account-run-id run1 --output-dir $out
python scripts/check_paper_account.py --db "$work/restart.db" --account-run-id run1
$env:PAPER_VERIFIER_DB_DIR = $work
python -m pytest -q tests/test_paper_account_verifier.py tests/test_paper_exposure_controls.py tests/test_paper_database.py tests/test_paper_account_3c2.py --junitxml="$work/targeted.xml"
$env:PAPER_CORRUPTION_CSV = "$out/corruption_test_results.csv"
python -m pytest -q --junitxml="$work/full.xml"
python scripts/report_paper_account.py --work-dir $work --output-dir $out
```

Only synthetic reports belong in Git. The databases and temporary test XML
remain local. The verifier cannot establish external price authenticity or
actual broker costs. No live, historical or prospective account was run.

## Acceptance

3C.3 PASS. Targeted pytest passed 62 tests and the full suite passed
360 tests with no skips or failures. Both runs reported the same two
pytest deprecations in AnyIO and Dash. All 18 compared tables had zero
restart mismatches. The three synthetic CSVs matched the reviewed baseline
after newline normalization.

## Evidence files

- [Standalone summary](results/paper_trading_3c3/verification_summary.json)
- [Daily reconciliation](results/paper_trading_3c3/daily_reconciliation.csv)
- [Fill reconciliation](results/paper_trading_3c3/fill_reconciliation.csv)
- [Corruption cases and diagnostics](results/paper_trading_3c3/corruption_test_results.csv)
- [Restart comparison by table](results/paper_trading_3c3/restart_reconciliation.csv)
- [Acceptance and actual test counts](results/paper_trading_3c3/acceptance_summary.json)

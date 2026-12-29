"""Aggregate the sanitized 3F.1 observation set and executed regression reports."""
import argparse
from collections import Counter
from pathlib import Path
import csv
import json

from paper_app import ROOT, build_digest
from paper_release_evidence import read_csv, records

OUT=ROOT/"results/paper_trading_3f1"


def write(name,rows):
    with (OUT/(name+".csv")).open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def main(full,runtime,corruption):
    suite=list(records(full))
    target=list(records(runtime))
    batches=[r for r in target if r["module"].endswith("test_staggered_runtime")]
    write("staggered_tests",batches)
    write("runtime_application_tests",target)
    recovery=[r for r in suite if any(k in r["module"] for k in
              ("test_paper_recovery","test_paper_state_recovery","test_paper_history"))]
    write("recovery_history_tests",recovery)
    browser=read_csv(OUT/"dashboard_validation.csv")
    corrupt=read_csv(corruption)
    comparison=read_csv(OUT/"before_after.csv")
    history=json.loads((OUT/"history_verification.json").read_text())
    synthetic=json.loads((OUT/"synthetic_verification.json").read_text())
    batch_ledger=read_csv(OUT/"opening_reconciliation.csv")
    clocks=read_csv(OUT/"clock.csv")
    cad=json.loads((OUT/"cad_verification.json").read_text())
    polls=read_csv(OUT/"readiness_observations.csv")
    times=list(dict.fromkeys(r["observed"] for r in polls))
    latest=[r for r in polls if r["observed"]==times[-1]]
    counts=[sum(r["status"]=="READY" for r in polls if r["observed"]==t) for t in times]
    for t in times:
        sample=[r for r in polls if r["observed"]==t]
        if len(sample)!=28 or len({r["symbol"] for r in sample})!=28:
            raise ValueError("incomplete diagnostic poll")
    totals=Counter(r["status"] for r in suite)
    failed=lambda rows:sum(r["status"]!="PASS" for r in rows)
    expected={"test_two_batches","test_kill_after_metal_commit_before_ack","test_exit_then_flip[True]","test_exit_then_flip[False]",
              "test_duplicate_commit_before_ack","test_three_batches","test_tampered_second_batch"}
    groups=[suite,target,batches,corrupt,browser,recovery,batch_ledger]
    ok=(all(rows and not failed(rows) for rows in groups)
        and expected.issubset({r["case"] for r in batches})
        and [r["status"] for r in comparison]==["FAIL","PASS"]
        and all(r["status"]=="PASS" and r["max_error_usd"]<=1e-6 for r in (history,synthetic))
        and max(float(r["max_error"]) for r in batch_ledger)<=1e-6
        and history["daily_valuations"]==15912 and history["completed_parents"]==439
        and history["fills"]==1204 and abs(history["ending_equity_usd"]-112109.61805902963)<=1e-6)
    stable=sum(r["ready_count"]=="3" for r in read_csv(OUT/"instrument_status.csv"))
    clock_ok=all(r["status"]=="Running" and abs(float(r["offset_seconds"]))<1 for r in clocks)
    ready=ok and clock_ok and len(times)==3 and stable==28 and cad["decision"]=="APPROVED"
    result=dict(build=build_digest(),engineering="PASS" if ok else "FAIL",
        operational="READY" if ready else "BLOCKED",observation="INACTIVE",
        tests=len(suite),passed=totals["PASS"],targeted=len(target),targeted_failed=failed(target),
        staggered=len(batches),staggered_failed=failed(batches),recovery_and_history=len(recovery),
        corruption=len(corrupt),browser=len(browser),browser_failed=failed(browser),
        ready_counts=counts,stable_symbols=stable,clock_ok=clock_ok,cad_revision=cad["decision"],
        final_blockers={r["symbol"]:r["initial_reason"] if r["status"]=="INVALID_QUOTE"
                        else r["status"] for r in latest if r["status"]!="READY"})
    (OUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("full","runtime","corruption"):
        parser.add_argument(name,type=Path)
    main(**vars(parser.parse_args()))

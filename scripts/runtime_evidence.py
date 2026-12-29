"""Export aggregate results of the isolated 3E exercise and regression runs."""
import argparse
import csv
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from qtrading.paper.runtime.report import snapshot
from scripts.check_paper_account import verify

OUT=ROOT/"results/paper_trading_3e"


def table(name,rows):
    with (OUT/(name+".csv")).open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)


def results(xml):
    return [dict(case=t.get("name"),seconds=t.get("time"),
                 status="FAIL" if any(t.find(k) is not None for k in ("error","failure","skipped")) else "PASS")
            for t in ElementTree.parse(xml).iter("testcase")]


def main(folder,full,target,health,original):
    tests=results(full)
    scenarios=results(target)
    table("runtime_scenario_tests",scenarios)
    table("recovery_tests",[r for r in scenarios if any(w in r["case"] for w in
        ("corruption","recovery","suspend","emergency","duplicate","outage","reconnection","tamper"))])
    database=folder/"continued.db"
    report=snapshot(database)
    stats=json.loads((folder/"run.json").read_text())
    sessions=stats.pop("results")
    independent=verify(database,"runtime_lab")
    table("execution_timing_tests",report["timing"])
    table("missed_execution_tests",[dict(kind="event",**m) for m in report["missed"]]+[
        dict(kind="test",**r) for r in scenarios if "missed" in r["case"] or "reconnection" in r["case"]])
    table("reconciliation_results",[dict(date=d["trading_date"],**r) for d,r in zip(report["daily"],sessions)])
    table("resource_usage",[stats])
    live=json.loads(health.read_text())
    with (OUT/"readiness_results.csv").open() as f:
        rows=list(csv.DictReader(f))
    with original.open() as f:
        corrupt=list(csv.DictReader(f))
    stable=sum(r["stable"]=="True" for r in rows)
    success=(tests and scenarios and corrupt and all(r["status"]=="PASS" for r in tests+scenarios+corrupt)
             and len(sessions)==len(report["daily"])>=60 and all(r["status"]=="PASS" and r["max_error_usd"]<=1e-6
             for r in sessions) and independent==sessions[-1] and independent["flipped_parents"]>0
             and len(report["timing"])==independent["fills"])
    result=dict(engineering="PASS" if success else "FAIL",operational="BLOCKED",
                stable=stable,unresolved=[r["symbol"] for r in rows if r["stable"]!="True"],
                approved=[r["symbol"] for r in rows if r["revision"]=="APPROVED"],
                dry_run={k:live[k] for k in ("observed","mode","status","ready")},
                full=len(tests),passed=sum(r["status"]=="PASS" for r in tests),
                runtime_tests=len(scenarios),corruption_detected=sum(r["status"]=="PASS" for r in corrupt),
                synthetic=independent)
    print(result)
    (OUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for key in ("folder","full","target","health","original"):
        parser.add_argument(key,type=Path)
    main(**vars(parser.parse_args()))

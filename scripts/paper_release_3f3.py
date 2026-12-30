"""Aggregate recorded 3F.3 evidence without copying any raw market rows."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from xml.etree import ElementTree

from audit_mt5_3f3 import publish
from paper_release_evidence import ROOT, build_digest, read_csv, records, POINTS

OUT=ROOT/"results/paper_trading_3f3"


def load(name):
    return json.loads((OUT/(name+".json")).read_text())


def collect(folder):
    fields=("symbol compatible completed last opening session_check warm revision revision_block "
            "revisions fx_source decision_fx mark_fx quote_status status").split()
    rows=[]
    for i in range(3):
        report=json.loads((folder/f"release-poll{i}.json").read_text())
        instruments=report["instruments"]
        if len(instruments)!=28 or {r["symbol"] for r in instruments}!=set(POINTS):
            raise ValueError("incomplete monitor report")
        for row in instruments:
            rows.append(dict(poll=i+1,utc=report["observed"],connection=report["status"],
                clock=report["clock_ok"],mapping="EXACT" if row["symbol"]==row["broker"] else "ALIAS",
                integrity="DISPUTED" if row["revisions"] else "REVIEW_REQUIRED" if row["revision_block"]
                else "VALIDATED" if row["session_check"]=="COMPLETE" else "INCOMPLETE",
                **{k:row.get(k) for k in fields}))
    publish(OUT,"readiness_observations",rows)
    return rows


def main(folder,full,target,corruption):
    rows=collect(folder)
    suite=list(records(full))
    focused=list(records(target))
    by_module=defaultdict(Counter)
    for row in suite:
        by_module[row["module"]][row["status"]]+=1
    publish(OUT,"full_suite",[dict(module=name,tests=sum(c.values()),passed=c["PASS"],failed=c["FAIL"])
                              for name,c in sorted(by_module.items())])
    publish(OUT,"acquisition_tests",focused)
    def table(name):
        return read_csv(OUT/(name+".csv"))
    browser=table("dashboard_validation")
    corrupt=read_csv(corruption)
    replay=table("snapshot_replay")
    audit=load("forensics")
    history=load("history_verification")
    synthetic=load("synthetic_verification")
    def failed(group):
        return sum(r["status"]!="PASS" for r in group)
    required={r["case"] for r in table("before_after")}
    modules={r["module"].split(".")[-1] for r in suite}
    ok=(all(g and not failed(g) for g in [suite,focused,browser,corrupt,replay])
        and required<={r["case"] for r in focused}
        and {"test_staggered_runtime","test_paper_history","test_paper_runtime","test_paper_recovery",
             "test_application","test_paper_account_verifier"}<=modules
        and len(replay)==len(POINTS) and audit["window"]["disputed_matches"]==audit["counts"]["close"]
        and audit["window"]["controls_matching"]==0
        and all(v["status"]=="PASS" and v["max_error_usd"]<=1e-6 for v in [history,synthetic])
        and history["daily_valuations"]==15912 and history["completed_parents"]==439
        and history["fills"]==1204 and abs(history["ending_equity_usd"]-112109.61805902963)<=1e-6)
    counts=[sum(r["status"]=="READY" for r in rows if r["poll"]==n) for n in range(1,4)]
    clear=all(r["integrity"]=="VALIDATED" and r["decision_fx"]==r["mark_fx"]=="OK" for r in rows)
    clock=all(r["clock"] for r in rows)
    eligible=ok and clear and clock and counts==[28]*3 and all(r["connection"]=="CONNECTED" for r in rows)
    result=dict(build=build_digest(),engineering="PASS" if ok else "FAIL",
        operational="READY" if eligible else "BLOCKED",data_integrity="PASS" if clear else "BLOCKED",
        observation="INACTIVE",tests=len(suite),passed=len(suite)-failed(suite),
        duration_seconds=float(ElementTree.parse(full).find("testsuite").get("time")),
        targeted=len(focused),targeted_failed=failed(focused),
        distinct_cases=len({(r["module"],r["case"]) for r in suite+focused}),
        corruption=len(corrupt),corruption_failed=failed(corrupt),browser=len(browser),browser_failed=failed(browser),
        ready_counts=counts,clock_ok=clock,blocked={r["symbol"]:r["integrity"] for r in rows
                                                   if r["poll"]==3 and r["status"]!="READY"})
    print(result)
    if not ok:
        raise ValueError("release evidence failed")
    (OUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("folder","full","target","corruption"):
        parser.add_argument(name,type=Path)
    main(**vars(parser.parse_args()))

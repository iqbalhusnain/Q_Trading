"""Build a sanitized local release record from the 3F review runs."""
import argparse
from contextlib import closing
import csv
import json
from pathlib import Path
from xml.etree import ElementTree

from paper_app import build_digest, read, ROOT, HOME, POINTS

OUT = ROOT / "results/paper_trading_3f"


def records(xml):
    suite = ElementTree.parse(xml)
    for case in suite.iter("testcase"):
        success = all(case.find(tag) is None for tag in ("error","failure","skipped"))
        yield dict(module=case.get("classname"),case=case.get("name"),
                   seconds=case.get("time"),status="PASS" if success else "FAIL")


def read_csv(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def publish(name, rows):
    with (OUT / name).open("w",newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(full, target, corrupt, root):
    suite, runtime = list(records(full)), list(records(target))
    browser = read_csv(OUT/"dashboard_validation.csv")
    daily = read_csv(OUT/"financial_reconciliation.csv")
    corruption = read_csv(corrupt)
    publish("runtime_integration_tests.csv", runtime)
    safety = [r for r in suite+runtime if any(
        term in r["case"] for term in ("broker","activation","safety","forbidden","gate","locked","read_only","causal","emergency","tamper"))]
    safety.extend(dict(module="browser",case=r["case"],seconds="",status=r["status"])
                  for r in browser if r["case"] in {"missing token","foreign origin","replay rejected",
                                                    "blocked activation","duplicate startup","shutdown"})
    publish("safety_verification.csv",safety)
    report = json.loads((root/"health.json").read_text())
    with closing(read(root/"monitor.sqlite")) as db:
        polls=[dict(r) for r in db.execute("SELECT * FROM health ORDER BY rowid DESC LIMIT 3")][::-1]
    if report["observed"] != polls[-1]["ts"] or report["mode"]!="DRY_RUN":
        raise ValueError("capture stopped, consistent dry-run monitor only")
    fields="symbol broker compatible completed last session_check quote_status offset_ms revision warm decision_fx mark_fx status".split()
    technical=[{k:r.get(k) for k in fields} for r in report["instruments"]]
    if len(technical)!=28 or {r["symbol"] for r in technical}!=set(POINTS):
        raise ValueError("incomplete universe")
    earlier=read_csv(OUT/"operational_readiness.csv")
    original={r["symbol"]:r.get("earlier_three",r.get("reason")) for r in earlier}
    for row in technical:
        row.update(earlier_three=original[row["symbol"]],operational="BLOCKED",
                   gate="Windows Time stopped. CADJPY pending review")
    publish("operational_readiness.csv",technical)
    failed=lambda rows:sum(r["status"]!="PASS" for r in rows)
    error=max(abs(float(value)) for r in daily for k,value in r.items() if k.endswith("_error"))
    required={"test_bridge","test_isolated_activation","test_cross_utc","test_staggered_schedules",
              "test_offline_catchup","test_unexpected_process_death_after_execution","test_end_to_end"}
    checks=[suite,runtime,corruption,browser,safety]
    success=(all(rows and not failed(rows) for rows in checks)
             and required.issubset({r["case"] for r in runtime}) and error<=1e-6 and len(daily)>=60
             and all((OUT/"screenshots"/(mode+".png")).is_file() for mode in ("dark","light"))
             and len(polls)==3 and not (root/"paper.db").exists())
    result=dict(build=build_digest(),engineering="PASS" if success else "FAIL",
                operational="BLOCKED",activated=False,tests=len(suite),passed=len(suite)-failed(suite),
                full_seconds=float(ElementTree.parse(full).find(".//testsuite").get("time")),
                targeted=len(runtime),targeted_failed=failed(runtime),
                browser=len(browser),browser_failed=failed(browser),corruption=len(corruption),
                daily_rows=len(daily),maximum_dashboard_error_usd=error,
                terminal=polls,unready=[r["symbol"] for r in technical if r["status"]!="READY"],
                metrics=read_csv(OUT/"performance_metrics.csv")[0])
    print(json.dumps(result,indent=2))
    (OUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for key in ("full","target","corrupt"):
        parser.add_argument(key,type=Path)
    parser.add_argument("--root",type=Path,default=HOME)
    main(**vars(parser.parse_args()))

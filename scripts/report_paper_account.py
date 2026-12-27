"""Combine standalone replay, restart comparison, mutation log and pytest XML."""
import argparse
import csv
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from check_paper_account import verify, write_csv
from demo_paper_portfolio import LEDGER_TABLES, compare_ledgers, extract_ledger


def test_counts(path):
    cases = ET.parse(path).findall(".//testcase")
    counts = {tag: sum(c.find(tag) is not None for c in cases) for tag in ("failure", "error", "skipped")}
    return dict(total=len(cases), passed=len(cases) - sum(counts.values()), **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    work, out = args.work_dir, args.output_dir
    paths = [work / name for name in ("uninterrupted.db", "restart.db")]
    results = [verify(paths[0], output=out), verify(paths[1])]
    left, right = map(extract_ledger, paths)
    rows, diff = compare_ledgers(left, right)
    restart = []
    for section, table in LEDGER_TABLES.items():
        failures = [row for row in rows if row["section"] == section and row["status"] == "FAIL"]
        restart.append(dict(table=table, uninterrupted=len(left[section]), restart=len(right[section]),
                            mismatches=len(failures), status="FAIL" if failures else "PASS"))
    write_csv(out / "restart_reconciliation.csv", restart)
    with (out / "corruption_test_results.csv").open(encoding="utf-8") as stream:
        mutations = list(csv.DictReader(stream))
    passed = sum(r["status"] == "PASS" and int(r["exit_code"]) != 0 and bool(r["diagnostic"])
                 for r in mutations)
    tests = {kind: test_counts(work / (kind + ".xml")) for kind in ("targeted", "full")}
    demo = json.loads((work / "out/acceptance_summary.json").read_text())["acceptance_items"]
    controls = {k: v["status"] for k, v in demo.items() if k != "11_deliverables_and_full_test_suite"}
    expected = dict(initial_equity_usd=100000, instruments=5, completed_parents=12, fills=26,
                    daily_valuations=860, position_marks=240, open_positions=0,
                    ending_equity_usd=98493.38390037818)
    baseline = Path(__file__).resolve().parents[1] / "results/paper_trading_3c2b"
    same = {p.name: (work / "out" / p.name).read_text() == p.read_text()
            for p in baseline.glob("synthetic_*.csv")}
    checks = dict(replay=all(r["status"] == "PASS" and r["max_error_usd"] <= 1e-6
                             and all(r[k] == v for k, v in expected.items()) for r in results),
                  restart=results[0] == results[1] and diff == 0 and all(r["status"] == "PASS" for r in rows),
                  tests=all(t["total"] == t["passed"] > 0 for t in tests.values()),
                  corruption=passed == len(mutations) > 0,
                  demo=bool(controls) and all(v == "PASS" for v in controls.values()),
                  baseline=bool(same) and all(same.values()))
    report = dict(status="PASS" if all(checks.values()) else "FAIL", checks=checks, pytest=tests,
                  corruption=dict(attempted=len(mutations), passed=passed, failed=len(mutations) - passed),
                  uninterrupted=results[0], restart=results[1], restart_max_error_usd=diff,
                  demo_controls=controls, baseline_csv_matches=same)
    (out / "acceptance_summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())

"""Merge executed JUnit cases and sanitized terminal audit results."""
import csv
import json
from pathlib import Path
import sys
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "results/paper_trading_3d"


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def main(work):
    suite = list(ElementTree.parse(work / "full.xml").iter("testcase"))
    targeted = list(ElementTree.parse(work / "target.xml").iter("testcase"))
    corruption = read(work / "corruption.csv")
    live, = read(OUTPUT / "connection_tests.csv")
    symbols = read(OUTPUT / "symbol_mapping.csv")
    overlap = read(OUTPUT / "historical_overlap_summary.csv")

    def passed(test):
        return all(test.find(tag) is None for tag in ("error", "failure", "skipped"))

    safety = [test for test in targeted if test.get("name").startswith(
        ("test_safety_", "test_partial_quarantine", "test_missing_momentum_sleeve"))]
    with (OUTPUT / "safety_tests.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["case","seconds","status"])
        for test in safety:
            writer.writerow([test.get("name"), test.get("time"), "PASS" if passed(test) else "FAIL"])
    ok = (suite and targeted and corruption and safety and all(map(passed,suite + targeted))
          and all(r["status"] == "PASS" for r in corruption))
    connected = live["connected"] == "True"
    expected = len(symbols)
    acquired = connected and expected > 0 and int(live["mapped"]) == int(live["histories"]) == expected
    ready = acquired and int(live["ready"]) == expected
    result = dict(engineering="PASS" if ok else "FAIL",
                  terminal_integration=("PASS" if ready else "FAIL") if connected else "BLOCKED",
                  data_acquisition=acquired, connected=connected, instruments=expected,
                  mapped=int(live["mapped"]), histories=int(live["histories"]),
                  warm=int(live["warm"]), ready=int(live["ready"]),
                  aligned=sum(int(r["aligned"] or 0) for r in overlap),
                  full_tests=len(suite), passed=sum(map(passed,suite)),
                  targeted_passed=sum(map(passed,targeted)), safety_passed=sum(map(passed,safety)),
                  corruption_detected=sum(r["status"]=="PASS" for r in corruption))
    print(json.dumps(result))
    (OUTPUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

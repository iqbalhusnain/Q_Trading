"""Generate aggregate readiness evidence from actual test and observation outputs."""
import csv
import json
from pathlib import Path
import statistics
import sys
from xml.etree import ElementTree

OUTPUT = Path(__file__).resolve().parents[1]/"results/paper_trading_3d1"


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def yes(value):
    return value == "True"


def summarize(tests, corruption):
    suite = list(ElementTree.parse(tests).iter("testcase"))
    errors = [r.get("name") for r in suite if any(r.find(k) is not None for k in ("skipped","failure","error"))]
    probes = read(corruption)
    rows = read(OUTPUT/"readiness_summary.csv")
    clock = read(OUTPUT/"clock_diagnostics.csv")
    revisions = read(OUTPUT/"revision_reconciliation.csv")
    sources = read(OUTPUT/"fx_dependency_report.csv")
    complete = len({r["symbol"] for r in rows}) == len(rows) == len(clock) == len(sources) == 28
    ok = complete and suite and not errors and probes and all(r["status"]=="PASS" for r in probes)
    stable = sum(yes(r["stable"]) for r in rows)
    ready = [sum(r["reason"]=="OK" or r["reason"].split("|")[i]=="READY" for r in rows) for i in range(3)]
    result = dict(engineering="PASS" if ok else "FAIL",
                  terminal_readiness="PASS" if complete and stable==len(rows) else "BLOCKED",
                  tests=len(suite), passed=len(suite)-len(errors), failures_or_skips=errors,
                  corruption_detected=sum(r["status"]=="PASS" for r in probes),
                  ready_before=8, ready_by_run=ready, stable_ready=stable,
                  prior_conversions_valid=sum(r["decision_fx"]=="OK" for r in sources),
                  mark_conversions_valid=sum(r["mark_fx"]=="OK" for r in sources),
                  review=[r["symbol"] for r in rows if r["revision"]=="REVIEW_REQUIRED"],
                  market_closed=[r["symbol"] for r in rows if r["status"]=="MARKET_CLOSED"],
                  other_blocks=[r["symbol"] for r in rows if not yes(r["stable"]) and
                                r["status"] not in ("MARKET_CLOSED","REVISED_BAR")],
                  samples=sum(int(r["samples"]) for r in clock),
                  future_before_wait=sum(int(r["FUTURE_QUOTE"]) for r in clock),
                  median_of_symbol_medians_ms=statistics.median(float(r["median_ms"]) for r in clock),
                  max_offset_ms=max(float(r["max_ms"]) for r in clock),
                  matched_revisions=sum(yes(r["stable"]) and yes(r["matches_recorded_revision"]) for r in revisions))
    (OUTPUT/"acceptance_summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(result)


if __name__ == "__main__":
    summarize(Path(sys.argv[1]),Path(sys.argv[2]))

"""Finish both historical continuations, then emit aggregate evidence only."""
import argparse
import csv
import json
from pathlib import Path
import sys
import time
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "scripts")]
from scripts.exercise_recovery import launch, reconcile, RUN, POINTS
from scripts.check_paper_account import verify
from qtrading.paper.backup import backup, restore


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def table(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def continuation(work, reference):
    source, copy = work / "recovered.db", work / "restored.db"
    log = work / "snapshot.json"
    if not log.exists():
        start = time.perf_counter()
        folder = backup(source, work / "snapshots", RUN)
        split = time.perf_counter()
        restore(folder, copy, RUN)
        info = read(folder / "manifest.json")
        write(log, dict(backup_seconds=split-start, restore_seconds=time.perf_counter()-split,
                        checkpoint=info["account"]["last_session"], bytes=(folder / "account.db").stat().st_size))
    for db in (source, copy):
        log = work / (db.stem + ".continuation")
        if not log.exists():
            write(log, launch(db, historical=True))
    baseline = verify(reference, RUN)
    write(work / "baseline.json", baseline)
    for db in (source, copy):
        result = reconcile(reference, db)
        actual = verify(db, RUN)
        if actual != baseline:
            raise ValueError((actual, baseline))
        write(work / (db.stem + ".comparison"), dict(actual=actual, reconciliation=result))
        print(db.name, result, flush=True)


def evidence(work, matrix, output):
    output.mkdir(parents=True, exist_ok=True)
    workers = read(work / "workers.json")
    history = dict(reference=read(work / "baseline.json"), workers=workers, snapshot=read(work / "snapshot.json"))
    metrics = [dict(operation=r["checkpoint"], seconds=r["seconds"], peak_bytes=r["peak_bytes"]) for r in workers]
    for key in ("backup", "restore"):
        metrics.append(dict(operation=key, seconds=history["snapshot"][key+"_seconds"], bytes=history["snapshot"]["bytes"]))
    for name in ("recovered", "restored"):
        history[name] = read(work / (name + ".comparison"))
        worker = read(work / (name + ".continuation"))
        result = history[name]["reconciliation"]
        metrics.extend([dict(operation=name, seconds=worker["seconds"], peak_bytes=worker["peak_bytes"], bytes=result["bytes"]),
                        dict(operation=name+"_verification", seconds=result["verify_seconds"])])
    write(output / "historical_recovery_summary.json", history)
    table(output / "performance_metrics.csv", metrics)
    cases = [read(matrix / (name + ".json.result")) for name in POINTS]
    for case in cases:
        case.pop("tables", None)
    table(output / "crash_checkpoint_matrix.csv", cases)
    keys = ("sessions", "fills", "discrepancy", "status")
    rows = [dict(checkpoint=r["checkpoint"], **{k:r.get(k) for k in keys}) for r in cases]
    for name in ("recovered", "restored"):
        rows.append(dict(checkpoint=name, **{k:history[name]["reconciliation"][k] for k in keys}))
    table(output / "recovery_reconciliation.csv", rows)
    suite = ElementTree.parse(work / "full.xml").getroot()
    outcomes = []
    for test in suite.iter("testcase"):
        outcomes.append(dict(test=test.attrib["name"], seconds=test.attrib["time"],
                             status="FAIL" if any(test.find(t) is not None for t in ("error","failure","skipped")) else "PASS"))
    groups = {}
    for name, prefix in (("concurrent_writer_tests","test_writer"), ("backup_restore_tests","test_backup"),
                         ("corruption_detection","test_corrupt[")):
        group = [r for r in outcomes if r["test"].startswith(prefix)]
        if name == "backup_restore_tests":
            group.extend(dict(test=r["checkpoint"], seconds=r["seconds"], status=r["status"])
                         for r in cases if r["checkpoint"] == "backup")
        table(output / (name + ".csv"), group)
        groups[name] = len(group)
    with (work / "corruption.csv").open() as f:
        corruption = list(csv.DictReader(f))
    demo = work / "postfix"
    synthetic = verify(demo / "uninterrupted.db", "run1")
    restarted = verify(demo / "restart.db", "run1")
    comparison = read(demo / "out/acceptance_summary.json")["acceptance_items"]["10_uninterrupted_vs_restart_identical"]
    passed = sum(r["status"] == "PASS" for r in outcomes)
    ok = bool(outcomes and passed == len(outcomes) and all(groups.values()) and corruption and
              all(r["status"] == "PASS" for r in corruption) and synthetic == restarted and
              comparison["status"] == "PASS" and all(history[k]["actual"] == history["reference"]
              for k in ("recovered", "restored")) and
              all(r["status"] == "PASS" for r in rows) and len(workers) >= 3 and
              sum(w["code"] != 0 for w in workers) >= 2)
    write(output / "acceptance_summary.json", dict(status="PASS" if ok else "FAIL", tests=len(outcomes),
          synthetic=synthetic, synthetic_restart=comparison, passed=passed, failed_or_skipped=len(outcomes)-passed, original_corruption_cases=len(corruption),
          checkpoints=len(cases), recovered=sum(r["status"]=="PASS" for r in cases), **groups))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reference", type=Path)
    mode.add_argument("--matrix", type=Path)
    args = parser.parse_args()
    if args.reference:
        continuation(args.work, args.reference)
    else:
        evidence(args.work, args.matrix, ROOT / "results/paper_trading_3c5")

"""Disposable crash supervisor. Only run under a fresh work directory."""
from pathlib import Path
import argparse
import json
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "scripts")]
from scripts.replay_paper_account import Calendar, RUN, replay
import psutil


def fixture():
    from scripts.demo_paper_portfolio import BARS
    from tp_svr_replication import causal_spread
    import pandas as pd
    frames = {}
    for s in ("EURUSD", "USDJPY", "XAUUSD"):
        frame = pd.DataFrame(BARS[s][:775])
        frame["datetime"] = pd.date_range("2000-01-01", periods=len(frame))
        frames[s] = frame
    return Calendar(frames, dict.fromkeys(frames, 1), causal_spread)


class Barrier:
    def __init__(self, target):
        self.target = target
        self.bar = -1
        self.action = None
        self.batch = []
        self.staged = 0

    def __call__(self, point, audit=None):
        if point == "batch_start":
            self.bar = audit["bar"]
            self.batch = audit["intents"]
            self.staged = 0
        if point == "before_stage":
            self.staged += 1
            if self.staged > 1 and len({a["symbol"] for a in self.batch}) > 1:
                self("multi")
        if point.startswith("during_"):
            self.action = point
            if point == "during_entry" and self.staged > 1 and any(
                    a["reason"] == "fresh_signal_after_scheduled_exit" for a in self.batch):
                self("shared")
            if point in ("during_exit", "during_flip_open"):
                return
        if point == "after_fill_insert" and self.action in ("during_exit", "during_flip_open"):
            if self.target == self.action:
                point = self.action
        if point == "daily_commit":
            if self.batch:
                self("fill_commit")
            elif self.bar == 602:
                self("idle_open")
        if self.target == point:
            print("BARRIER", point, self.bar, flush=True)
            sys.stdin.readline()
            raise RuntimeError("unexpected release")


def worker(db, target, historical, stop):
    hook = Barrier(target)
    if target == "backup":
        from qtrading.paper.backup import backup
        backup(db, db.parent / "interrupted", RUN, progress=lambda *args: hook("backup"))
        return
    cal = Calendar.load(ROOT / "m15_data") if historical else fixture()
    replay(cal, db, restart=target == "partial_commit", resume=db.exists(), stop=stop, hook=hook)


def launch(db, target="finish", historical=False, stop=None, paused=None):
    args = [sys.executable, __file__, str(db), "--worker", target]
    if historical:
        args.append("--historical")
    if stop:
        args.extend(["--stop", str(stop)])
    started = time.perf_counter()
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    barrier = None
    peak = 0
    try:
        for line in proc.stdout:
            if line.startswith("BARRIER "):
                _, name, bar = line.split()
                assert target == name
                barrier = int(bar)
                if paused:
                    paused()
                peak = psutil.Process(proc.pid).memory_info().peak_wset
                proc.kill()
                break
            print(line.strip(), flush=True)
        code = proc.wait()
        if target != "finish":
            assert barrier is not None and code != 0, (target, code)
        elif code != 0:
            raise RuntimeError(f"worker failed {db} {code}")
        else:
            peak = json.loads(db.with_suffix(".json").read_text())["peak_rss_bytes"]
        return dict(checkpoint=target, pid=proc.pid, bar=barrier, code=code,
                    seconds=time.perf_counter()-started, peak_bytes=peak)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def history(work):
    work.mkdir(parents=True, exist_ok=False)
    db = work / "recovered.db"
    records = []
    for target in ("after_fill_insert", "partial_commit", "during_flip_open", "finish"):
        records.append(launch(db, target, True, 14900))
        (work / "workers.json").write_text(json.dumps(records, indent=2))
        print(records[-1], flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--worker")
    parser.add_argument("--historical", action="store_true")
    parser.add_argument("--stop", type=int)
    args = parser.parse_args()
    if args.worker:
        worker(args.path, args.worker, args.historical, args.stop)
    elif args.historical:
        history(args.path)
    else:
        matrix(args.path)




POINTS = ("before_stage", "after_stage", "before_fill", "after_fill_insert", "after_position_persist",
          "after_cash_ledger_insert", "strategy_written", "fill_commit", "partial_commit", "during_flip_open",
          "during_exit", "shared", "multi", "during_daily_valuation_persist", "session_inputs", "daily_commit",
          "idle_open", "backup")


def reconcile(reference, db):
    from scripts.demo_paper_portfolio import compare_ledgers, extract_ledger, LEDGER_TABLES
    from scripts.check_paper_account import verify
    t = time.perf_counter()
    result = verify(db, RUN)
    seconds = time.perf_counter()-t
    rows, delta = compare_ledgers(extract_ledger(reference, RUN), extract_ledger(db, RUN))
    ok = all(r["status"] == "PASS" for r in rows) and result["max_error_usd"] <= 1e-6 and delta <= 1e-6
    if not ok:
        raise ValueError([r for r in rows if r["status"] != "PASS"][:2])
    return dict(status=result["status"], tables=len(LEDGER_TABLES), fills=result["fills"], discrepancy=delta,
                verify_seconds=seconds, sessions=result["daily_valuations"], bytes=db.stat().st_size)


def matrix(work, points=POINTS):
    from qtrading.paper.backup import snapshot
    from qtrading.paper.recovery import validate
    work.mkdir(parents=True, exist_ok=True)
    ref = work / "reference.db"
    seed = work / "seed.db"
    if not ref.exists():
        launch(ref)
    if not seed.exists():
        launch(seed, stop=601)
    for point in points:
        out = work / (point + ".json.result")
        if out.exists() and json.loads(out.read_text())["status"] == "PASS" and points == POINTS:
            continue
        import uuid
        db = work / (point + uuid.uuid4().hex + ".db")
        snapshot(seed, db)
        record = dict(checkpoint=point)
        try:
            record.update(launch(db, point))
            meta = validate(db, RUN)
            record.update(committed=meta["financial"]["daily_valuations"],
                          retained_fills=meta["financial"]["fills"])
            if point == "idle_open":
                assert meta["financial"]["open_positions"] > 0
            if point == "backup":
                assert not list((work / "interrupted").glob("paper-*"))
            if point == "partial_commit":
                assert meta["partial_flip"]
            if point != "backup":
                assert record["committed"] == record["bar"] + (
                    1 if point in ("fill_commit", "daily_commit", "idle_open", "partial_commit") else 0)
            snapshot(db, work / (db.stem + ".prefix"))
            db.with_suffix(".json").write_text("{malformed")
            resumed = launch(db)
            record.update(new_pid=resumed["pid"], resume_seconds=resumed["seconds"])
            record.update(reconcile(ref, db))
        except Exception as exc:
            record.update(status="FAIL", error=str(exc))
        print(record, flush=True)
        out.write_text(json.dumps(record, indent=2))


if __name__ == "__main__":
    main()

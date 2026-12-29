"""Run distinct read-only terminal connections against a private working copy."""
import json
import sqlite3
import time
from mt5_diagnostics import Adapter, POINTS, LOT_UNITS, Path, sys, closing, inspect, open_cache
from mt5_revisions import write, OUT


def run(folder, terminal, candidate):
    folder.mkdir(exist_ok=False)
    path = folder/"working.sqlite"
    with closing(sqlite3.connect(candidate.resolve().as_uri()+"?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(path)) as dst:
            src.backup(dst)
    for i in range(3):
        with closing(Adapter()) as api, closing(open_cache(path)) as cache:
            if not api.connect(terminal):
                raise ConnectionError
            rows = inspect(api,POINTS,LOT_UNITS,{},None,300,cache,True)
            (folder/f"run{i}.json").write_text(json.dumps(rows))
            print(i,sum(r["status"]=="READY" for r in rows),flush=True)
        if i<2:
            time.sleep(10)
    publish(folder)


def publish(folder):
    rounds = [json.loads(p.read_text()) for p in sorted(folder.glob("run*.json"))]
    if len(rounds)!=3 or any([r["symbol"] for r in rows]!=list(POINTS) for rows in rounds):
        raise ValueError("incomplete audit")
    for group in zip(*rounds):
        row = group[-1]
        row["checks"] = "|".join(r["status"] for r in group)
        row["mapping"] = "EXACT" if row.get("broker")==row["symbol"] else "CHECK"
        row["stable"] = all(r["status"]=="READY" for r in group)
        row["reason"] = "OK" if row["stable"] else row["checks"]
    if len(sys.argv)>4:
        import mt5_revisions
        mt5_revisions.OUT = Path(sys.argv[4])
    for name,columns in {
        "readiness_summary":"broker mapping compatible completed last source_utc age_seconds offset_ms initial_reason quote_status revision warm fx_source decision_fx mark_fx status stable reason",
        "session_completeness":"opening_ts opening last completed missing_weekdays session_check",
        "contract_validation":"base quote digits point tick_size contract contract_difference minimum maximum step compatible",
        "fx_dependency_report":"fx_source direction fx_date decision_fx mark_fx quote_status warm status"
    }.items():
        write(name+".csv",[{k:r.get(k) for k in ["symbol"]+columns.split()} for r in rounds[-1]])


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve(),sys.argv[2],Path(sys.argv[3]))

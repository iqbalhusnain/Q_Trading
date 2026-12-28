import argparse
import csv
import json
from pathlib import Path
import sys
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"src"), str(ROOT/"scripts")]
from run_backtest import POINTS, LOT_UNITS
from qtrading.paper.market_data.mt5_adapter import Adapter
from qtrading.paper.market_data.market_cache import open_cache
from qtrading.paper.market_data.audit import inspect


def report(folder, rows, connected):
    folder.mkdir(parents=True, exist_ok=True)
    for name, fields in {
        "symbol_mapping":"broker",
        "instrument_specifications":"base quote digits point tick_size contract minimum maximum step visible contract_difference",
        "market_data_quality":"completed last missing_weekdays revisions",
        "indicator_readiness":"warm er_class vol_class",
        "historical_overlap_summary":"aligned local_only broker_only max_abs_open max_abs_high max_abs_low max_abs_close max_abs_spread signal_differences matched_start_signal_differences"
    }.items():
        with (folder/(name+".csv")).open("w", newline="") as f:
            w = csv.DictWriter(f, ["symbol","status"]+fields.split(), extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    with (folder/"connection_tests.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["connected","mapped","histories","warm","ready"])
        w.writerow([connected, sum("broker" in r for r in rows), sum("completed" in r for r in rows),
                    sum(bool(r.get("warm")) for r in rows), sum(r["status"]=="READY" for r in rows)])


def compare_cached(cache, rows):
    from qtrading.paper.market_data.audit import indicators, overlap, load
    for row in rows:
        if "completed" in row:
            s = row["symbol"]
            bars = load(cache, s+"|"+row["broker"])
            _, signals = indicators([v[3] for v in bars.values()])
            row.update(overlap(ROOT/"m15_data"/(s+"_D1.csv"), bars, POINTS[s], signals))


def main(mode):
    p = argparse.ArgumentParser()
    p.add_argument("--terminal")
    p.add_argument("--cache", type=Path, default=Path.home()/".qtrading"/"mt5.sqlite")
    p.add_argument("--mapping", type=Path)
    p.add_argument("--report", type=Path)
    p.add_argument("--age", type=int, default=300)
    p.add_argument("--audit", action="store_true")
    args = p.parse_args()
    if args.age <= 0:
        p.error("positive age required")
    connected = False
    rows = [dict(symbol=s,status="TERMINAL_DISCONNECTED") for s in POINTS]
    try:
        with closing(Adapter()) as api:
            connected = api.connect(args.terminal)
            if mode == "connection":
                print("CONNECTED" if connected else "TERMINAL_DISCONNECTED")
                return int(not connected)
            if connected:
                config = json.loads(args.mapping.read_text()) if args.mapping else {}
                common = (api, POINTS, LOT_UNITS, config, None, args.age)
                if mode == "universe":
                    rows = inspect(*common)
                else:
                    args.cache.parent.mkdir(parents=True, exist_ok=True)
                    with closing(open_cache(args.cache)) as cache:
                        rows = inspect(*common, cache, mode=="sync", None, args.audit)
                        if args.audit:
                            compare_cached(cache, rows)
    except (ImportError, ConnectionError):
        connected = False
    except Exception:
        print("Diagnostic failed. Check dedicated cache, configuration and terminal.")
        return 2
    if args.report:
        report(args.report, rows, connected)
    for row in rows:
        print(json.dumps(row))
    return int(not connected or any(r["status"]!="READY" for r in rows))

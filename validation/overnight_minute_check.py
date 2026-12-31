"""Read-only, event-specific verification of the December 30 M1 evidence.

Use the isolated diagnostic snapshot and two retained NPZ downloads. No
connection to MT5. Comparison copies never enter a market cache.
"""
import argparse
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np


START = int(datetime(2026, 12, 30, tzinfo=timezone.utc).timestamp())
END = START + 86400
MINUTE = START + (16*60+24)*60


def fingerprint(rows):
    return hashlib.sha256(json.dumps(rows, allow_nan=False).encode()).hexdigest()


def verify(folder, symbol, body, window):
    with np.load(folder/str(window)/(symbol+".npz"), allow_pickle=False) as data:
        point = json.loads(str(data["spec"]))["point"]
        raw = data["minutes"]
        daily = data["daily"]
    if point != body["point"] or not np.all(np.diff(raw["time"]) > 0):
        raise ValueError("precision or ordering")

    def fields(row):
        return [float(row[k]) for k in ("open","high","low","close")] + [
            float(row["spread"])*point, int(row["tick_volume"])]

    rows = {int(r["time"]):fields(r) for r in raw if START <= r["time"] < END}
    if len(rows) != body["minute_count"] or max(rows) != body["minute_last"]:
        raise ValueError("minute coverage")
    day, = daily[daily["time"] == START]
    bars = list(rows.values())
    if fields(day) != [bars[0][0], max(b[1] for b in bars), min(b[2] for b in bars),
                       bars[-1][3], min(b[4] for b in bars), sum(b[5] for b in bars)]:
        raise ValueError("later D1 differs from M1")
    recorded = body["minute_sha256"]
    if fingerprint(rows) == recorded:
        return "unchanged", fingerprint(rows)

    # Test the specific differences inferred from Dec 30. Require an exact
    # whole-session fingerprint, not just matching daily aggregates.
    version = fingerprint(rows)
    minute = rows[MINUTE]
    if symbol == "GBPCHF":
        ticks = np.load(folder/"ticks"/(symbol+".npy"), allow_pickle=False)
        selected = ticks[(ticks["time"] >= MINUTE) & (ticks["time"] < MINUTE+60)]
        if len(selected) != minute[5] or selected[0]["bid"] != minute[0]:
            raise ValueError("tick evidence")
        minute[0] = float(selected[1]["bid"])
        minute[5] -= 1
        difference = "M1 open and tick volume"
    else:
        minute[4] = 0.0
        difference = "M1 spread"
    if fingerprint(rows) != recorded:
        raise ValueError(f"unexplained difference for {symbol}")
    return difference, version


def main(folder):
    path = (folder/"diagnostic.sqlite").resolve().as_uri()
    with closing(sqlite3.connect(path+"?mode=ro", uri=True)) as db:
        records = db.execute("SELECT symbol,payload FROM candle_checks WHERE stamp=? "
                             "AND successor=? AND state='FINALIZED' ORDER BY symbol",
                             (START,END)).fetchall()
    if len(records) != 28 or len({s.split("|")[0] for s,_ in records}) != 28:
        raise ValueError("incomplete or duplicate finalizations")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["symbol","minute_utc","difference","both_windows_match_evidence"])
    for key, payload in records:
        symbol = key.split("|")[0]
        if not symbol.isalpha() or key != symbol+"|"+symbol:
            raise ValueError("mapping")
        first, second = [verify(folder,symbol,json.loads(payload),w) for w in (0,1)]
        if first != second:
            raise ValueError("retrieval disagreement")
        writer.writerow([symbol,"" if first[0]=="unchanged" else "2026-12-30T16:24Z",
                         first[0],first == second])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    main(parser.parse_args().folder)

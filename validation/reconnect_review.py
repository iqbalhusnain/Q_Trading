"""Read-only terminal journal and tick corroboration. No account or MT5 API.

Supply the terminal's YYYYMMDD.log files in order. Times in these Windows
journals use the workstation clock, not the candle or broker timezone.
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys


sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from qtrading.paper.market_data.corroboration import incidents, minute_check


def compare_files(folder, start, end):
    """Read exported evidence without modifying a cache or querying MT5.

    Input interval is half open, UTC, and must contain completed minutes.
    No inference that a row absent from both sources represents a holiday.
    """
    import numpy as np
    if start % 60 or end % 60 or end <= start:
        raise ValueError("whole minute interval required")
    for path in sorted(folder.glob("*.npz")):
        if len(path.stem)!=6 or not path.stem.isalpha():
            raise ValueError("unexpected symbol")
        with np.load(path,allow_pickle=False) as sample:
            bars=sample["minutes"]
            ticks=sample["ticks"]
            if float(sample["received"])<end:
                raise ValueError("interval includes unconfirmed minutes")
            if np.any(np.diff(bars["time"])<=0) or np.any(np.diff(ticks["time_msc"])<0):
                raise ValueError("nonchronological evidence")
            with np.load(folder.parent/"0"/path.name,allow_pickle=False) as spec:
                point=json.loads(str(spec["spec"]))["point"]
            for stamp in range(start,end,60):
                i,j=np.searchsorted(ticks["time_msc"],[stamp*1000,(stamp+60)*1000])
                selected=ticks[i:j]
                bar=bars[bars["time"]==stamp]
                minute=bar[0] if len(bar) else None
                raw=minute_check(stamp,selected,minute,point)
                grid=minute_check(stamp,selected,minute,point,display_grid=True)
                yield dict(symbol=path.stem,utc=datetime.fromtimestamp(stamp,timezone.utc).isoformat(),
                           raw="/".join(raw) or "MATCH",display="/".join(grid) or "MATCH",
                           zero_spread=None if minute is None else bool(minute["spread"]==0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offset-minutes", type=int)
    parser.add_argument("--snapshots", type=Path)
    parser.add_argument("--start", type=datetime.fromisoformat, required=True)
    parser.add_argument("--end", type=datetime.fromisoformat, required=True)
    parser.add_argument("logs", nargs="*", type=Path)
    args = parser.parse_args()
    if args.snapshots:
        if args.logs or any(d.tzinfo is None or d.microsecond for d in (args.start,args.end)):
            parser.error("provide explicit time zones for snapshots, without logs")
        rows=list(compare_files(args.snapshots,int(args.start.timestamp()),int(args.end.timestamp())))
        if len({r["symbol"] for r in rows})!=28:
            parser.error("incomplete instrument inventory")
        writer=csv.DictWriter(sys.stdout,rows[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        sys.exit(2 if any(v["raw"]!="MATCH" for v in rows) else 0)
    if args.offset_minutes is None or not args.logs:
        parser.error("provide journal files and their local UTC offset")
    zone = timezone(timedelta(minutes=args.offset_minutes))
    events = incidents(args.logs,zone,args.start,args.end)
    print(json.dumps(dict(events=[(dt.isoformat(),kind) for dt,kind in events],
                          continuous_connectivity_proven=False)))

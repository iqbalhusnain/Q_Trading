"""Read-only terminal journal and tick corroboration. No account or MT5 API.

Supply the terminal's YYYYMMDD.log files in order. Times in these Windows
journals use the workstation clock, not the candle or broker timezone.
"""
import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sys


def incidents(paths, zone, start, end):
    """Report missed connections without publishing raw terminal log lines."""
    if start >= end or start.tzinfo is None or end.tzinfo is None:
        raise ValueError("explicit increasing UTC interval required")
    expected = start.astimezone(zone).date()
    last = end.astimezone(zone).date()
    events = []
    for path in paths:
        if path.stem != expected.strftime("%Y%m%d"):
            raise ValueError("unordered or missing journal day")
        expected += timedelta(days=1)
        text = path.read_text(encoding="utf-16-le")
        if not re.search(r"\d\d:\d\d:\d\d\.\d+", text):
            raise ValueError("unrecognized terminal log")
        for line in text.splitlines():
            match = re.search(r"(\d\d:\d\d:\d\d\.\d+).*?\bNetwork\b.*?"
                              r"(connection .*?lost|terminal synchronized)", line, re.I)
            if not match:
                continue
            dt = datetime.strptime(path.stem+match[1], "%Y%m%d%H:%M:%S.%f")
            when = dt.replace(tzinfo=zone).astimezone(timezone.utc)
            if start <= when < end:
                events.append((when, "LOSS" if match[2].lower().endswith("lost") else "SYNC"))
    if expected != last+timedelta(days=1):
        raise ValueError("incomplete journal date range")
    if events != sorted(events, key=lambda x:x[0]):
        raise ValueError("clock or journal ordering")
    return events


def minute_check(start, ticks, minute, point, *, display_grid=False):
    """Isolated cross-check of one *closed* minute. Never infer a missing bar.

    Raw tick counts are reported separately. They need not use the broker's
    bar-volume convention. Optional secondary display check follows the
    existing review_3f4.corroborate representation check. Never approve data.
    """
    point = Decimal(str(point))
    if start % 60 or not point.is_finite() or point <= 0:
        raise ValueError("invalid interval or grid")
    def units(value):
        raw = Decimal(str(value))/point
        if display_grid and raw.is_finite():
            exact = raw.to_integral_value()
            if abs(float(value)-float(exact*point)) <= math.ulp(float(value)):
                return exact
        return raw
    if minute is None or not len(ticks):
        return ["NO_EVIDENCE"]
    if int(minute["time"]) != start or minute["tick_volume"] <= 0:
        return ["INVALID_MINUTE"]
    bids, spreads = [], []
    previous = start*1000
    for tick in ticks:
        now = int(tick["time_msc"])
        if not previous <= now < (start+60)*1000:
            return ["INVALID_TIME"]
        previous = now
        bid, ask = (units(tick[k]) for k in ("bid","ask"))
        if (not all(v.is_finite() and v == v.to_integral_value() for v in (bid,ask))
                or not 0 < bid <= ask or tick["bid"] > tick["ask"]):
            return ["INVALID_QUOTE"]
        bids.append(bid)
        spreads.append(ask-bid)
    observed = [bids[0],max(bids),min(bids),bids[-1],min(spreads)]
    recorded = [units(minute[k]) for k in ("open","high","low","close")]
    recorded.append(Decimal(str(minute["spread"])))
    issues = [key for key,a,b in zip(("OPEN","HIGH","LOW","CLOSE","SPREAD"),observed,recorded) if a!=b]
    if len(ticks) != minute["tick_volume"]:
        issues.append("COUNT_DIFFERENCE")
    return issues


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

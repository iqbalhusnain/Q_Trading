"""Private diagnostic capture only. No account, feed cache or simulated writer."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import statistics
import time
import uuid

from paper_app import POINTS, synchronized
from qtrading.paper.market_data.mt5_adapter import Adapter, mapping


def capture(source,name):
    started=time.time()
    rates=source.daily(name,12)
    tick,reason=source.sample(name,300)
    if len(rates)<2:
        raise ValueError("short history")
    keys=("time","open","high","low","close","spread","tick_volume")
    rates=[{k:float(r[k]) for k in keys} for r in rates]
    opens=[r["time"] for r in rates]
    cadence=statistics.median(b-a for a,b in zip(opens,opens[1:]))
    raw=json.dumps(rates[-2:],sort_keys=True,allow_nan=False)
    return dict(request=started,received=time.time(),rates=rates[-2:],tick=tick,
                quote=reason,witness=opens[-1],estimate=opens[-1]+cadence,
                fingerprint=hashlib.sha256(raw.encode()).hexdigest())


def interval(now,records,witnesses):
    # Estimates change polling cadence only. A changed source opening
    # is the only transition event. No inferred bar is ever saved.
    distances=[r["estimate"]-now for r in records if "estimate" in r]
    ages=[now-t for t in witnesses.values()]
    if any(-90<=d<=90 for d in distances) or any(a<65 for a in ages):
        return 5
    if any(-3600<=d<=360 for d in distances) or any(a<310 for a in ages):
        return 30
    if any(a<3660 for a in ages):
        return 60
    return min([300]+[max(1,d-305) for d in distances if d>360])


def run(hours,once):
    folder=Path.home()/".qtrading"/"rollover"
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-")+uuid.uuid4().hex+".jsonl")
    terminal=os.environ.get("QTRADING_TERMINAL")
    openings,witnesses={},{}
    deadline=time.monotonic()+hours*3600
    clock_time=0
    with path.open("x",encoding="utf-8") as stream,closing(Adapter()) as source:
        connected=False
        while time.monotonic()<deadline:
            if time.time()-clock_time>=300:
                clock_ok=synchronized()
                clock_time=time.time()
            records=[]
            try:
                if not connected:
                    connected=source.connect(terminal)
                if not connected:
                    raise ConnectionError
                names=source.symbols()
                for s in POINTS:
                    try:
                        name=mapping(s,names,{})
                        row=capture(source,name)
                        if s in openings and row["witness"]>openings[s]:
                            witnesses[s]=row["received"]
                            row["transition"]=True
                        openings[s]=row["witness"]
                        records.append(dict(row,symbol=s,broker=name))
                    except (ValueError,ConnectionError) as exc:
                        records.append(dict(symbol=s,error=type(exc).__name__))
            except ConnectionError:
                source.close()
                connected=False
            stream.write(json.dumps(dict(utc=time.time(),clock_checked=clock_time,clock_ok=clock_ok,
                    connected=connected,observations=records),allow_nan=False)+"\n")
            stream.flush()
            os.fsync(stream.fileno())
            print(datetime.now(timezone.utc).isoformat(),connected,len(records),flush=True)
            if once:
                return
            time.sleep(min(interval(time.time(),records,witnesses) if connected else 60,
                           max(0,deadline-time.monotonic())))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--hours",type=float,default=30)
    parser.add_argument("--once",action="store_true")
    args=parser.parse_args()
    run(args.hours,args.once)

"""Use the 3F.3 recorder with isolated, timed production finalization. No account."""
from contextlib import closing
import argparse
import json
import os
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from record_mt5_rollover import Adapter, POINTS, capture, interval, mapping, synchronized
from qtrading.paper.market_data.market_cache import open_cache, refresh, last_check
from qtrading.paper.market_data.mt5_adapter import compatible


def observe(api, cache, symbol, name):
    row = capture(api,name)
    spec = api.specification(name)
    if not compatible(symbol,spec):
        raise ValueError("contract")
    key = symbol+"|"+name
    row.update(symbol=symbol,broker=name,validation_start=time.time())
    try:
        refresh(cache,api,key,name,spec["point"],row["validation_start"])
    except (ValueError,ConnectionError) as exc:
        row["hold"] = type(exc).__name__
    row.update(validation_end=time.time(),check=last_check(cache,key))
    if row["check"] and row["check"][2]!=row["witness"]:
        row["hold"]="rollover during sample"
    return row


def run(once=False):
    root=Path.home()/".qtrading"/"rollover"/("validation-"+uuid.uuid4().hex)
    root.mkdir(parents=True)
    terminal=os.environ.get("QTRADING_TERMINAL")
    deadline=time.monotonic()+30*3600
    openings,seen={},{}
    clock_time=0
    with closing(open_cache(root/"diagnostic.sqlite")) as cache, (root/"samples.jsonl").open("x") as fp:
        with closing(Adapter()) as api:
            connected=False
            while time.monotonic()<deadline:
                if time.time()-clock_time>=300:
                    clock_time=time.time()
                    clock=synchronized()
                rows=[]
                try:
                    connected=connected or api.connect(terminal)
                    if not connected:
                        raise ConnectionError
                    names=api.symbols()
                    for s in POINTS:
                        try:
                            r=observe(api,cache,s,mapping(s,names,{}))
                            if s in openings and r["witness"]>openings[s]:
                                seen[s]=r["received"]
                                r["transition"]=True
                            openings[s]=r["witness"]
                            rows.append(r)
                        except (ConnectionError,ValueError) as exc:
                            rows.append(dict(symbol=s,error=type(exc).__name__))
                    if any(r.get("error")=="ConnectionError" or r.get("hold")=="ConnectionError" for r in rows):
                        raise ConnectionError
                except ConnectionError:
                    api.close()
                    connected=False
                fp.write(json.dumps(dict(utc=time.time(),clock_checked=clock_time,clock_ok=clock,
                    connected=connected,observations=rows),allow_nan=False)+"\n")
                fp.flush()
                os.fsync(fp.fileno())
                print("Connected",connected,"samples",len(rows),"holds",
                      sum("hold" in r or "error" in r for r in rows),flush=True)
                if once:
                    break
                time.sleep(interval(time.time(),rows,seen) if connected else 60)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--once",action="store_true")
    run(parser.parse_args().once)

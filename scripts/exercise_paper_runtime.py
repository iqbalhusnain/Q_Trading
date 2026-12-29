"""Isolated deterministic event stream for runtime verification."""
import json
import math
from pathlib import Path
import sys
import time

import pandas as pd
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from scripts.demo_paper_portfolio import BARS
from run_backtest import POINTS
from qtrading.paper.runtime.engine import Runtime, initialize, LAB
from qtrading.paper.backup import backup, restore
from qtrading.paper.recovery import validate

DATES = pd.bdate_range("2010-01-01",periods=800).strftime("%Y-%m-%d").tolist()
CORE = ("EURUSD","USDJPY","XAUUSD")


def price(s,i):
    if s in CORE:
        return BARS[s][i]
    mid = (100 if s.endswith("JPY") else 1)*(1+0.001*math.sin(i))
    return dict(open=mid,close=mid,high=mid*1.01,low=mid*.99,spread=POINTS[s]*2)


def seed(symbols):
    return {s:[[DATES[i],b["open"],b["close"],b["spread"]] for i in range(600)
               for b in [price(s,i)]] for s in symbols}


def frame(i,symbols=CORE,delay=5):
    date=DATES[i]
    def at(n):
        return date+f"T00:{n//60:02}:{n%60:02}Z"
    refs,ticks,closes={},{},{}
    for s in symbols:
        b=price(s,i)
        refs[s]=b["open"]
        bid=b["open"]+b["spread"]*.25
        ticks[s]=[dict(source=at(1),seen=at(1),bid=bid,ask=bid+b["spread"]),
                  dict(source=at(delay),seen=at(delay),bid=bid,ask=bid+b["spread"])]
        closes[s]=dict(bid=b["close"],ask=b["close"]+b["spread"],high=b["high"],low=b["low"])
    return dict(date=date,references=refs,ticks=ticks,scheduled=at(0),decision=at(4),execution=at(delay)),dict(
        date=date,closes=closes,confirmed=DATES[i+1]+"T00:00:02Z")


def run(folder):
    folder.mkdir(parents=True,exist_ok=False)
    path=folder/"lab.db"
    start=time.perf_counter()
    initialize(path, seed(POINTS),"synthetic-28-v1",synthetic=True)
    rt=Runtime(path)
    rows=[]
    for i in range(600,670):
        syms=[s for s in POINTS if not (i==610 and s=="EURCHF")]
        op,end=frame(i,syms,65 if i==621 else 5)
        if i==641:
            op["offline"]=True
            op["ticks"]["XAUUSD"]=[]
        rt.opening(**op)
        if i==634:
            rt.close()
            snap=backup(path,folder/"archives",LAB)
            path=restore(snap,folder/"continued.db",LAB)
            rt=Runtime(path)
            assert rt.opening(**op)=="duplicate"
        result=rt.completed(**end)
        assert rt.completed(**end)=="duplicate"
        rows.append(result["financial"])
        if i%10==0:
            print(i,rows[-1]["fills"],flush=True)
    rt.close()
    report=validate(path,LAB)
    mem=psutil.Process().memory_info()
    (folder/"run.json").write_text(json.dumps(dict(seconds=time.perf_counter()-start,
        peak_bytes=getattr(mem,"peak_wset",mem.rss),sqlite_bytes=path.stat().st_size,results=rows)))
    print(report["financial"])


if __name__=="__main__":
    run(Path(sys.argv[1]))

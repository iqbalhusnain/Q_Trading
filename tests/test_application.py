import sys, sqlite3, json
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from qtrading.paper.runtime import scheduler as s

class Feed:
    def connect(self,path): return True
    def close(self): pass

@pytest.mark.parametrize("reason",["MISSING_FX","STALE_QUOTE","REVISED_BAR"])
def test_recover(tmp_path,monkeypatch,reason):
    rows=[dict(symbol=k,opening_ts=1,status="READY",session_check="COMPLETE") for k in s.POINTS]
    monkeypatch.setattr(s,"inspect",lambda *a:rows)
    def poll(): return s.Monitor(tmp_path,mode="DRY_RUN",api=Feed()).poll()["transitions"]
    assert poll()==[]
    for r in rows:r.update(opening_ts=2,status=reason)
    blocked=poll()
    rows[0]["status"]="READY"
    assert poll()==[rows[0]["symbol"]]
    assert blocked==[]
    for r in rows:r["status"]="READY"
    assert len(poll())==27
    assert not poll()

from scripts.exercise_paper_runtime import frame, seed, CORE, DATES, price
from qtrading.paper.runtime.engine import Runtime, initialize, instant
from qtrading.paper.runtime.bridge import deliver, eligible
from qtrading.paper.market_data.market_cache import open_cache
from qtrading.paper.runtime.report import snapshot
from contextlib import closing

def test_bridge(tmp_path,monkeypatch):
    path=tmp_path/"account.db"
    initialize(path,seed(CORE),"mock",synthetic=True)
    rows=[]
    monkeypatch.setattr(s,"inspect",lambda *a:rows)
    class Market(Feed):
        def daily(self,name,n): return [dict(time=t,open=price(name,i)["open"])]
        def quote(self,name,*args):
            p=price(name,i)
            return dict(bid=p["open"],ask=p["open"]+p["spread"],source_utc=t+2),"READY"
    feed=Market()
    monitor=s.Monitor(tmp_path,mode="DRY_RUN",api=feed)
    rt=Runtime(path)
    try:
        for i in range(600,603):
            t=instant(DATES[i]+"T00:00:00Z").timestamp()
            now=iter([t+2+j/10 for j in range(100)])
            rows[:]=[dict(symbol=k,broker=k,opening_ts=t,status="READY",session_check="COMPLETE") for k in CORE]
            with closing(open_cache(tmp_path/"feed.sqlite")) as cache,cache:
                for k in CORE:
                    v=price(k,i-1)
                    cache.execute("INSERT INTO completed_d1 VALUES(?,?,?,?)",
                       (k+"|"+k,instant(DATES[i-1]+"T00:00:00Z").timestamp(),
                        json.dumps([v[a] for a in ("open","high","low","close","spread")]),t))
            report=monitor.poll()
            assert deliver(tmp_path,rt,report,feed,clock=lambda:next(now))=="opened"
            rt.close()
            rt=Runtime(path)
            assert deliver(tmp_path,rt,report,feed,clock=lambda:next(now))=="awaiting successor"
        assert len(snapshot(path)["daily"])==2
        assert rt.reconcile()["financial"]["fills"]==2
    finally:
        rt.close()

def test_gate():
    rows=[dict(symbol=k,status="READY",compatible=True,warm=True,session_check="COMPLETE",
        revision_block=False,source_utc=0,decision_fx="OK",mark_fx="OK",revision="APPROVED") for k in s.POINTS]
    samples=[dict(observed=f"1970-01-01T00:00:0{i}Z",status="CONNECTED",instruments=rows) for i in range(3)]
    assert eligible(samples,True,True,4)
    assert not eligible(samples,False,True,4)
    next(r for r in rows if r["symbol"]=="CADJPY")["revision"]="REVIEW_REQUIRED"
    assert not eligible(samples,True,True,4)

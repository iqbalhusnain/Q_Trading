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
            if i==601:
                rows[0]["status"]="MISSING_FX"
                assert deliver(tmp_path,rt,monitor.poll(),feed,clock=lambda:next(now))=="awaiting validation"
                rt.close()
                rt=Runtime(path)
                rows[0]["status"]="READY"
            report=monitor.poll()
            assert deliver(tmp_path,rt,report,feed,clock=lambda:next(now))=="opened"
            rt.close()
            rt=Runtime(path)
            assert deliver(tmp_path,rt,report,feed,clock=lambda:next(now))=="awaiting successor"
        with closing(sqlite3.connect(tmp_path/"monitor.sqlite")) as q:
            assert q.execute("SELECT count(*) FROM delivery WHERE processed IS NOT NULL").fetchone()[0]==9
        assert len(snapshot(path)["daily"])==2
        assert rt.reconcile()["financial"]["fills"]==2
    finally:
        rt.close()

def test_gate():
    rows=[dict(symbol=k,broker=k,history_digest="mock",status="READY",compatible=True,warm=True,session_check="COMPLETE",
        revision_block=False,source_utc=0,decision_fx="OK",mark_fx="OK",revision="APPROVED") for k in s.POINTS]
    samples=[dict(observed=f"1970-01-01T00:00:0{i}Z",status="CONNECTED",instruments=rows) for i in range(3)]
    assert eligible(samples,True,True,4)
    assert not eligible(samples,False,True,4)
    next(r for r in rows if r["symbol"]=="CADJPY")["revision"]="REVIEW_REQUIRED"
    assert not eligible(samples,True,True,4)

def test_isolated_activation(tmp_path):
    from qtrading.paper.runtime.bridge import activate,stamp
    from qtrading.paper.market_data.readiness import record,digest
    from qtrading.paper.runtime.engine import INACTIVE
    from qtrading.paper.recovery import validate
    import time
    now=time.time()
    rows=[]
    with closing(open_cache(tmp_path/"feed.sqlite")) as cache:
        for k,history in seed(s.POINTS).items():
            key=k+"|"+k
            bars={int(instant(d+"T00:00:00Z").timestamp()):[o,max(o,c),min(o,c),c,spread]
                  for d,o,c,spread in history}
            with cache:
                cache.executemany("INSERT INTO completed_d1 VALUES(?,?,?,?)",
                    [(key,t,json.dumps(b),now) for t,b in bars.items()])
            record(cache,key,bars,"mock")
            record(cache,key,bars,"mock",digest(bars))
            rows.append(dict(symbol=k,broker=k,history_digest=digest(bars),status="READY",compatible=True,warm=True,
                session_check="COMPLETE",revision_block=False,source_utc=now-8,
                decision_fx="OK",mark_fx="OK",revision="APPROVED"))
    samples=[dict(observed=stamp(now-i),status="CONNECTED",instruments=rows) for i in (3,2,1)]
    with pytest.raises(PermissionError):
        activate(tmp_path,samples,True,True,"")
    activate(tmp_path,samples,True,True,"START SIMULATED OBSERVATION")
    path=tmp_path/"paper.db"
    assert validate(path,INACTIVE)["financial"]["fills"]==0
    with closing(Runtime(path,prospective=True)) as rt:
        assert not rt.check()
        with pytest.raises(sqlite3.IntegrityError):
            rt.c.execute("UPDATE runtime_control SET start_utc=NULL")
        with pytest.raises(Exception,match="pre-activation|before activation"):
            rt.opening(**frame(600)[0])

def test_cross_utc(tmp_path):
    path=tmp_path/"lab.db"
    initialize(path,seed(CORE),"mock",synthetic=True)
    with closing(Runtime(path)) as rt:
        op,end=frame(600)
        op["scheduled"]=op["date"]+"T23:59:59Z"
        from datetime import timedelta
        midnight=instant(op["scheduled"])+timedelta(seconds=1)
        op.update(ticks={},decision=(midnight+timedelta(seconds=1)).isoformat(),
                  execution=(midnight+timedelta(seconds=2)).isoformat())
        end["confirmed"]=DATES[601]+"T23:00:00Z"
        rt.opening(**op)
        rt.completed(**end)
        assert rt.reconcile()["financial"]["daily_valuations"]==1

def test_offline_catchup(tmp_path):
    path=tmp_path/"lab.db"
    initialize(path,seed(CORE),"mock",synthetic=True)
    with closing(Runtime(path)) as rt:
        for i in range(600,603):
            op,end=frame(i)
            op.update(ticks={},decision=DATES[605]+"T00:00:01Z",execution=DATES[605]+"T00:00:02Z",offline=True)
            end.update(confirmed=DATES[605]+"T00:00:03Z")
            rt.opening(**op)
            rt.completed(**end)
        assert rt.reconcile()["financial"]["fills"]==0
        assert snapshot(path)["missed"]

def test_staggered_schedules(tmp_path):
    path=tmp_path/"lab.db"
    initialize(path,seed(CORE),"mock",synthetic=True)
    with closing(Runtime(path)) as rt:
        op,end=frame(600)
        rt.opening(**op)
        rt.completed(**end)
        op,end=frame(601)
        local=dict.fromkeys(CORE,op["scheduled"])
        local["USDJPY"]=op["scheduled"]=op["date"]+"T00:00:03Z"
        rt.opening(**op,local_openings=local)
        rt.completed(**end)
        report=snapshot(path)
        assert len(report["timing"])==2
        for item in report["timing"]:
            assert item["scheduled"]==local[item["symbol"]]
            assert item["latency_seconds"]==(2 if item["symbol"]=="USDJPY" else 5)
        assert rt.reconcile()["financial"]["max_error_usd"]<=1e-6

def test_monitor_nonfinite_and_expired(tmp_path,monkeypatch):
    rows=[dict(symbol="EURUSD",opening_ts=10,status="READY",session_check="COMPLETE")]
    monkeypatch.setattr(s,"inspect",lambda *a:rows)
    monitor=s.Monitor(tmp_path,mode="DRY_RUN",api=Feed())
    monitor.poll()
    rows[0].update(opening_ts=20,z=float("nan"))
    report=monitor.poll()
    assert report["instruments"][0]["z"] is None and report["ready"]==0
    rows[0].update(opening_ts=30,z=0,status="READY")
    assert monitor.poll()["transitions"]==["EURUSD"]
    with closing(sqlite3.connect(tmp_path/"monitor.sqlite")) as db:
        assert db.execute("SELECT expired FROM delivery WHERE opening=20").fetchone()[0]
    rows[0].update(opening_ts=20)
    assert not monitor.poll()["transitions"]

def test_changed_history_blocks_init(tmp_path):
    rows=[dict(symbol=k,broker=k,status="READY",history_digest="wrong") for k in s.POINTS]
    with closing(open_cache(tmp_path/"feed.sqlite")) as cache:
        with pytest.raises(ValueError,match="history changed"):
            s.initialization(cache,tmp_path/"paper.db",rows)
    assert not (tmp_path/"paper.db").exists()

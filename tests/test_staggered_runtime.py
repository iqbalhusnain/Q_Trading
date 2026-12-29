"""Instrument-local openings through production monitoring, accounting and verification."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(ROOT/"scripts")]
from scripts.exercise_paper_runtime import DATES, price
from scripts.check_paper_account import verify
from qtrading.paper.runtime import scheduler
from qtrading.paper.runtime.engine import initialize, Runtime, LAB, instant
from qtrading.paper.runtime.bridge import deliver
from qtrading.paper.market_data.market_cache import open_cache


def epoch(i):
    return instant(DATES[i]+"T00:00:00Z").timestamp()


class Tape:
    def __init__(self, root, monkeypatch, tracks, initial=None):
        self.root = root
        self.path = root/"account.db"
        self.tracks = tracks
        self.factor = {}
        self.rows = {}
        self.current = {}
        self.asked = []
        self.t = epoch(600)
        history = {}
        for k in tracks:
            history[k] = [[DATES[i],p["open"],p["close"],p["spread"]]
                          for i in range(600) for p in [self.bar(k,i)]]
        initialize(self.path, history, "mock", synthetic=True)
        self.rt = Runtime(self.path)
        monkeypatch.setattr(scheduler,"inspect",lambda *args:list(self.rows.values()))
        self.monitor = scheduler.Monitor(root, mode="DRY_RUN", api=self)
        for k in tracks:
            self.advance(k,600 if initial is None or k in initial else 599)
        self.t=epoch(600)+3
        assert self.poll()=="opened"

    def connect(self,path): return True
    def close(self): pass

    def restart(self):
        self.rt.close()
        self.rt = Runtime(self.path)

    def clock(self):
        self.t += .01
        return self.t

    def bar(self,k,i):
        source,shift = self.tracks[k]
        p=price(source,i+shift)
        return {f:p[f]*(1000 if k=="XAUUSD" and source!="XAUUSD" else 1)
                for f in ("open","high","low","close","spread")}

    def advance(self,k,i,hour=0,status="READY",delay=3):
        ts=epoch(i)+3600*hour
        self.t=ts+delay
        if k in self.rows:
            prev=self.rows[k]["opening_ts"]
            b=self.bar(k,i-1)
            with closing(open_cache(self.root/"feed.sqlite")) as db, db:
                db.execute("INSERT INTO completed_d1 VALUES(?,?,?,?)",
                           (k+"|"+k,prev,json.dumps(list(b.values())),self.t))
        self.current[k]=i
        self.rows[k]=dict(symbol=k,broker=k,opening_ts=ts,status=status,session_check="COMPLETE")

    def daily(self,k,n):
        return [dict(time=self.rows[k]["opening_ts"],open=self.bar(k,self.current[k])["open"])]

    def quote(self,k,*args):
        self.asked.append(k)
        p=self.bar(k,self.current[k])
        bid=p["open"]*self.factor.get(k,1)
        return dict(bid=bid,ask=bid+p["spread"],source_utc=self.t),"READY"

    def poll(self):
        return deliver(self.root,self.rt,self.monitor.poll(),self,clock=self.clock)

    def pending(self):
        row=self.rt.c.execute("SELECT raw FROM runtime_open").fetchone()
        return json.loads(row[0]) if row else None

    def result(self):
        return verify(self.path,LAB)


@pytest.fixture
def tape(tmp_path,monkeypatch):
    a=Tape(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0),"XAUUSD":("EURUSD",0)})
    yield a
    a.rt.close()


def test_later_open(tape):
    tape.advance("EURUSD",601)
    # A missing metal successor must prevent premature valuation.
    assert tape.poll()=="awaiting successor"
    assert not tape.result()["daily_valuations"]


def test_two_batches(tmp_path,monkeypatch):
    tracks={"EURUSD":("EURUSD",0),"XAUUSD":("EURUSD",0)}
    a=Tape(tmp_path,monkeypatch,tracks,initial={"EURUSD"})
    try:
        assert set(a.pending()["opens"])=={"EURUSD"}
        a.advance("XAUUSD",600,1)
        assert a.poll()=="opened"
        assert set(a.pending()["opens"])==set(tracks)
        assert a.result()["daily_valuations"]==0
    finally:
        a.rt.close()

def confirm(a,i):
    # Provide a confirmed predecessor via the same production completion interface
    # used by the synthetic runtime. No states or pending actions are inserted.
    closes={}
    for k in a.pending()["opens"]:
        b=a.bar(k,i)
        closes[k]=dict(bid=b["close"],ask=b["close"]+b["spread"],low=b["low"],high=b["high"])
    return a.rt.completed(DATES[i],closes,DATES[i+1]+"T00:00:01Z")


def open_fx(a):
    confirm(a,600)
    a.advance("EURUSD",601)
    assert a.poll()=="opened"
    assert set(a.pending()["opens"])=={"EURUSD"}
    assert a.result()["fills"]==1


@pytest.mark.parametrize("restart",[False,True])
def test_fx_before_metal(tape,restart):
    a=tape
    open_fx(a)
    if restart:
        a.restart()
    a.advance("XAUUSD",601,1)
    assert a.poll()=="opened"
    assert a.result()["fills"]==2
    assert a.result()["daily_valuations"]==1
    first,second=a.rt.c.execute("SELECT symbol,execution_ts_utc FROM fills ORDER BY id")
    assert first[0]=="EURUSD" and second[0]=="XAUUSD"
    assert (instant(second[1])-instant(first[1])).total_seconds()==pytest.approx(3600,abs=.1)
    a.restart()
    assert a.poll()=="awaiting successor"
    assert a.result()["fills"]==2
    a.advance("EURUSD",602)
    assert a.poll()=="awaiting successor"
    assert a.result()["daily_valuations"]==1
    a.advance("XAUUSD",602,1)
    assert a.poll()=="opened"
    assert a.result()["daily_valuations"]==2
    assert a.result()["max_error_usd"]<=1e-6


def test_three_batches(tmp_path,monkeypatch):
    a=Tape(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0),"USDJPY":("USDJPY",0),"XAUUSD":("EURUSD",0)})
    try:
        open_fx(a)
        for hour,k in enumerate(["USDJPY","XAUUSD"],1):
            a.advance(k,601,hour)
            assert a.poll()=="opened"
            a.restart()
            assert a.result()["fills"]==hour+1
        assert len(a.pending()["followups"])==2
        assert confirm(a,601)["financial"]["max_error_usd"]<=1e-6
        assert a.result()["local_bars"]==3*602
    finally:a.rt.close()


@pytest.mark.parametrize("delay,expected",[(90,2),(301,1)])
def test_blocked_and_expired(tape,delay,expected):
    a=tape
    open_fx(a)
    a.advance("XAUUSD",601,1,status="MISSING_FX")
    assert a.poll()=="awaiting validation"
    a.restart()
    a.t+=delay
    a.rows["XAUUSD"]["status"]="READY"
    assert a.poll()=="opened"
    assert a.result()["fills"]==expected
    assert a.poll()=="awaiting successor"
    assert a.result()["fills"]==expected
    if expected==1:
        assert a.pending()["followups"][0]["misses"][0]["reason"]=="offline"


@pytest.mark.parametrize("ratio",[14.4,15])
def test_cap_across_batches(tape,ratio):
    a=tape
    p=a.bar("EURUSD",600)
    a.factor["EURUSD"]=(p["close"]+p["spread"])/(ratio*a.bar("EURUSD",601)["open"])
    open_fx(a)
    a.advance("XAUUSD",601,1)
    assert a.poll()=="opened"
    result=a.result()
    assert result["max_error_usd"]<=1e-6
    n=a.rt.c.execute("SELECT abs(qty)*price*multiplier FROM fills WHERE symbol='XAUUSD'").fetchone()
    if ratio==15:
        assert n is None
        from qtrading.paper.runtime.report import snapshot
        report=snapshot(a.path)
        assert len(report["timing"])==1
        assert report["missed"][-1]["reason"]=="gross_exposure_cap"
        assert a.rt.c.execute("SELECT category FROM accounting_incidents").fetchone()[0]=="gross_exposure_cap"
    else:
        target=100000+(1-2*ratio)*100000/28
        assert 0<target<100000/28
        assert n[0]==pytest.approx(target,abs=1e-6)
    confirm(a,601)


@pytest.mark.parametrize("late",[False,True])
def test_exit_then_flip(tmp_path,monkeypatch,late):
    a=Tape(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0),"XAUUSD":("XAUUSD",13)})
    try:
        for i in range(601,621):
            for k in a.tracks:
                a.advance(k,i)
            assert a.poll()=="opened"
        confirm(a,620)
        a.advance("EURUSD",621,status="STALE_QUOTE" if late else "READY",delay=310 if late else 3)
        assert a.poll()=="opened"
        a.restart()
        a.rows["EURUSD"]["status"]="READY"
        a.advance("XAUUSD",621,1)
        assert a.poll()=="opened"
        day=a.pending()
        exit_batch=day["followups"][0] if late else day
        assert [r["action"] for r in exit_batch["intents"]]==["exit"]
        assert [r["action"] for r in day["followups"][int(late)]["intents"]]==["flip_close","flip_open"]
        assert a.result()["flipped_parents"]==1
        assert confirm(a,621)["financial"]["max_error_usd"]<=1e-6
    finally:a.rt.close()


def test_expired_earlier_instrument_does_not_expire_later_one(tape):
    a=tape
    confirm(a,600)
    a.advance("EURUSD",601)
    a.advance("XAUUSD",601,1)
    assert a.poll()=="opened"
    assert a.pending()["misses"][0]["reason"]=="offline"
    assert a.result()["fills"]==1
    assert a.rt.c.execute("SELECT symbol FROM fills").fetchone()[0]=="XAUUSD"
    assert confirm(a,601)["financial"]["max_error_usd"]<=1e-6


def test_duplicate_commit_before_ack(tape):
    a=tape
    open_fx(a)
    a.advance("XAUUSD",601,1)
    assert a.poll()=="opened"
    with closing(sqlite3.connect(a.root/"monitor.sqlite")) as c,c:
        c.execute("UPDATE delivery SET processed=NULL WHERE symbol='XAUUSD'")
    a.restart()
    asked=len(a.asked)
    assert a.poll()=="awaiting successor"
    assert len(a.asked)==asked
    assert a.result()["fills"]==2
    with closing(sqlite3.connect(a.root/"monitor.sqlite")) as c:
        assert c.execute("SELECT processed FROM delivery WHERE symbol='XAUUSD' ORDER BY opening DESC").fetchone()[0]


def test_simultaneous_snapshot_then_metal(tmp_path,monkeypatch):
    a=Tape(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0),"USDJPY":("USDJPY",0),"XAUUSD":("EURUSD",0)})
    try:
        confirm(a,600)
        for k in ["EURUSD","USDJPY"]:
            a.advance(k,601)
        assert a.poll()=="opened"
        for qty,px,mult,rate in a.rt.c.execute("SELECT qty,price,multiplier,quote_to_usd_rate FROM fills"):
            assert abs(qty)*px*mult*rate==pytest.approx(100000/28,abs=1e-6)
        a.advance("XAUUSD",601,1)
        assert a.poll()=="opened"
        assert a.result()["fills"]==3
        assert confirm(a,601)["financial"]["max_error_usd"]<=1e-6
    finally:a.rt.close()


def test_tampered_second_batch(tape):
    from qtrading.paper.runtime.engine import encode
    open_fx(tape)
    tape.advance("XAUUSD",601,1)
    assert tape.poll()=="opened"
    raw=tape.pending()
    raw["followups"][0]["execution"]=raw["execution"]
    tape.rt.c.execute("UPDATE runtime_open SET raw=?,checksum=?", encode(raw))
    with pytest.raises(Exception,match="nonchronological execution"):
        tape.result()

def test_kill_after_metal_commit_before_ack(tape):
    """Terminate a separate account writer after SQLite commit, before queue ack."""
    import subprocess
    a=tape
    open_fx(a)
    a.advance("XAUUSD",601,1)
    report=a.monitor.poll()
    a.rt.close()
    symbol="XAUUSD"
    payload=dict(report=report,bar=a.daily(symbol,1),tick=a.quote(symbol)[0],t=a.t)
    program="""
import json,sys
from pathlib import Path
sys.path[:0]=["src","scripts","."]
from scripts.exercise_paper_runtime import Runtime
from qtrading.paper.runtime.bridge import deliver
root=Path(sys.argv[1])
data=json.loads(sys.stdin.readline())
class Broker:
    def daily(self,s,n):
        assert s=="XAUUSD"
        return data["bar"]
    def quote(self,s,*args):
        assert s=="XAUUSD"
        return data["tick"],"READY"
def clock():
    data["t"]+=.01
    return data["t"]
rt=Runtime(root/"account.db")
opening=rt.opening
def barrier(*args,**kwargs):
    assert opening(*args,**kwargs)=="ok"
    print("METAL COMMITTED",flush=True)
    sys.stdin.readline()
rt.opening=barrier
deliver(root,rt,data["report"],Broker(),clock=clock)
"""
    proc=subprocess.Popen([sys.executable,"-c",program,str(a.root)],cwd=ROOT,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        proc.stdin.write(json.dumps(payload)+"\n")
        proc.stdin.flush()
        assert proc.stdout.readline().strip()=="METAL COMMITTED"
    finally:
        proc.kill()
        proc.wait(timeout=15)
        a.rt=Runtime(a.path)
    assert proc.returncode!=0
    def receipts():
        return [tuple(r) for r in a.rt.c.execute(
            "SELECT fill_id,order_id,event_identity,execution_ts_utc,qty,price FROM fills ORDER BY id")]
    original=receipts()
    assert len(original)==2
    with closing(sqlite3.connect(a.root/"monitor.sqlite")) as c:
        assert c.execute("SELECT processed FROM delivery WHERE symbol=? ORDER BY opening DESC LIMIT 1",
                         (symbol,)).fetchone()[0] is None
    assert a.poll()=="awaiting successor"
    assert a.poll()=="awaiting successor"
    assert receipts()==original
    assert confirm(a,601)["financial"]["max_error_usd"]<=1e-6
    assert a.result()["daily_valuations"]==2

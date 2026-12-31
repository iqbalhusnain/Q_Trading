"""No terminal, genuine authorization, or real account is used here."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from qtrading.paper.market_data import receipts as r
from qtrading.paper.market_data.market_cache import open_cache,load
from qtrading.paper.market_data.readiness import decision,record,digest
from qtrading.paper.market_data.reconnect import Watch,held,schema,compare
from qtrading.paper.market_data.mt5_adapter import Adapter

T=1798588800
K="GBPCHF|GBPCHF"


def example():
    obs=[1.,2.,.8,1.,.0001]
    return dict(company="Fixture",server="Offline",symbol="GBPCHF",broker="GBPCHF",
                stamp=T,cutoff=T,session="2026-12-30",original=obs+[7],replacement=obs+[8],
                original_minutes="a"*64,replacement_minutes="b"*64,evidence="c"*64,
                original_binding="d"*64,manifest="e"*64,series=digest({T:obs}))


def authorize(book,key,item):
    return r.issue(book,key,item,"test-ref","fixture only","LAB APPROVE GBPCHF 2026-12-30",scope="LAB")


def seed(cache,item):
    hist={T:item["replacement"][:5]}
    with cache:
        cache.execute("insert into completed_d1 values(?,?,?,?)",(K,T,json.dumps(hist[T]),T+86400))
        q={str(T):item["replacement"]}
        cache.execute("""insert into candle_checks(symbol,stamp,successor,state,observed,recorded,payload,reason)
                     values(?,?,?,'FINALIZED',?,?,?,'test')""",
                      (K,T,T+86400,T+86400,T+86400,json.dumps(dict(candidate=q,rollups=q,repeat=q,
                                                                    minute_sha256=item["replacement_minutes"]))))
    record(cache,K,hist,"fixture pending")


def test_durable_volume_receipt_and_duplicate(tmp_path):
    item=example()
    book,key=r.open_book(tmp_path,True)
    with closing(book):
        x=authorize(book,key,item)
        assert x==authorize(book,key,item)
        with pytest.raises(sqlite3.IntegrityError):
            book.execute("delete from receipts")
    book,key=r.open_book(tmp_path)
    with closing(book),closing(open_cache(":memory:")) as cache:
        seed(cache,item)
        y=r.lookup(book,"GBPCHF",item["session"])
        assert r.verify_receipt(y,item,key,"LAB")==x["mac"]
        with pytest.raises(ValueError):
            r.verify_receipt(y,item,key,"OPERATOR")
        with pytest.raises(ValueError):
            r.verify_receipt(y,item,b"0"*32,"LAB")
        r.bind(cache,book,key,[item],"LAB")
        r.bind(cache,book,key,[item],"LAB")
        assert cache.execute("select count(*) from decisions").fetchone()==(2,)
        assert decision(cache,K,load(cache,K))=="APPROVED"
        r.check_cache(cache,book,key,"LAB",("Fixture","Offline"))
        with pytest.raises(ValueError):
            r.check_cache(cache,book,key,"LAB",("Fixture","Wrong"))
        cache.execute("update candle_checks set payload=replace(payload,?,?)",("b"*64,"f"*64))
        with pytest.raises(ValueError):
            r.check_cache(cache,book,key,"LAB")


@pytest.mark.parametrize("name",["company","server","session","symbol","broker","original","replacement",
                                 "original_minutes","replacement_minutes","series","evidence","original_binding","manifest"])
def test_reject_field_changes(tmp_path,name):
    item=example()
    book,key=r.open_book(tmp_path,True)
    with closing(book):
        receipt=authorize(book,key,item)
        other=deepcopy(item)
        if name in ("original","replacement"):
            other[name][-1]+=3
        else:
            other[name]="f"*64
        with pytest.raises(ValueError):
            r.verify_receipt(receipt,other,key,"LAB")
        receipt["body"]["item"]=other
        with pytest.raises(ValueError):
            r.verify_receipt(receipt,item,key,"LAB")


@pytest.mark.parametrize("field",["reason","reference","confirmation"])
def test_missing_authorization(tmp_path,field):
    book,key=r.open_book(tmp_path,True)
    with closing(book):
        args=dict(reason="review",reference="individual",confirmation="LAB APPROVE GBPCHF 2026-12-30")
        args[field]=""
        with pytest.raises(ValueError):
            r.issue(book,key,example(),scope="LAB",**args)
        assert not list(book.execute("select * from receipts"))


def test_receipt_batch_rolls_back_and_rejects_disk_lab(tmp_path):
    item=example()
    book,key=r.open_book(tmp_path,True)
    with closing(book),closing(open_cache(":memory:")) as c,closing(open_cache(tmp_path/"disk")) as disk:
        seed(c,item)
        authorize(book,key,item)
        with pytest.raises(ValueError,match="missing individual"):
            r.bind(c,book,key,[item,dict(item,symbol="USDJPY")],"LAB")
        assert decision(c,K,load(c,K))=="REVIEW_REQUIRED"
        assert c.execute("pragma application_id").fetchone()[0]==0
        with pytest.raises(ValueError):
            r.bind(disk,book,key,[item],"LAB")
        with pytest.raises(ValueError):
            r.bind(c,book,key,[item],"OPERATOR")
        assert not list(disk.execute("select * from decisions"))


class Market:
    def __init__(self):
        typ=[("time","i8"),("open","f8"),("high","f8"),("low","f8"),("close","f8"),
             ("spread","i8"),("tick_volume","i8")]
        self.rows=np.array([(T-86400,1,1,1,1,1,1),(T,1,1,1,1,1,1)],dtype=typ)
        self.m=np.array([(T,1,1,1,1,1,1),(T+60,1,1,1,1,1,1)],dtype=typ)
        self.q=np.array([(T*1000,1.,1.00001)],dtype=[("time_msc","i8"),("bid","f8"),("ask","f8")])
    def daily(self,s,n):return self.rows
    def minutes(self,s,n):return self.m
    def ticks(self,s,a,b):return self.q


def watch(c,source):
    schema(c)
    w=Watch.__new__(Watch)
    w.c,w.source,w.now=c,source,T+60
    w.begin([(T+1,"SYNC",T)],0)
    return w


@pytest.mark.parametrize("fault",["spread","price","missing","volume","future","zero"])
def test_monitor_hold_before_publication(tmp_path,fault):
    s=Market()
    if fault=="spread":s.m[0]["spread"]=0
    if fault=="price":s.m[0]["open"]=1.01
    if fault=="missing":s.q=s.q[:0]
    if fault=="volume":s.m[0]["tick_volume"]=0
    if fault=="future":s.m[-1]["time"]=T+120
    if fault=="zero":s.q[0]["ask"]=0
    with closing(open_cache(tmp_path/"db")) as c:
        w=watch(c,s)
        for _ in range(2):
            with pytest.raises(ValueError,match="RECONNECT"):
                w.check(K,"GBPCHF",.00001,T+60)
        assert not load(c,K)
        assert c.execute("select count(*) from feed_scans").fetchone()[0]<=1
        assert held(c,K)==(fault in ("price","spread"))
    with closing(open_cache(tmp_path/"db")) as c:
        w=watch(c,Market())
        if fault in ("spread","price"):
            with pytest.raises(ValueError,match="CONFLICT"):
                w.check(K,"GBPCHF",.00001,T+60)
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("delete from feed_conflicts")
        else:
            w.check(K,"GBPCHF",.00001,T+60)


def test_journal_gap_and_standby(tmp_path,monkeypatch):
    now=datetime.fromtimestamp(T).replace(hour=16,minute=25)
    stamp=now.timestamp()
    log=tmp_path/(now.strftime("%Y%m%d")+".log")
    log.write_text("16:23:59.000 Network authorized on Test through example\n"
                   "16:23:26.100 Network connection lost\n16:24:00.001 Network terminal synchronized",
                   encoding="utf-16-le")
    class Source:
        def journal(self):return tmp_path,"fixture"
    monkeypatch.setattr("qtrading.paper.market_data.reconnect.sleep_counter",lambda:100)
    with closing(open_cache(":memory:")) as c:
        schema(c)
        c.execute("insert into feed_events values(?,'POLL',0)",(stamp-500,))
        Watch(c,Source(),stamp)
        kinds={row[0] for row in c.execute("select kind from feed_events")}
        assert {"GAP","LOSS","SYNC","STANDBY"}<=kinds


def test_adapter_tick_boundary():
    assert not set(Adapter.__slots__) & {"order_send","order_check","dispatch","_api","login"}
    a=Adapter.__new__(Adapter)
    a._all_ticks=0
    a._history=lambda *args:Market().q
    assert len(a.ticks("GBPCHF",T,T+60))==1
    assert not len(a.ticks("GBPCHF",T-60,T))
    with pytest.raises(ConnectionError):
        a.ticks("GBPCHF",T,T+86401)

def test_flagged_bid_witness():
    from qtrading.paper.market_data.reconnect import compare
    s=Market()
    ticks=np.array([(T*1000,1.,1.00001,6),(T*1000+1,1.,1.00003,4),
                    (T*1000+2,1.,1.00002,6)],
                   dtype=[("time_msc","i8"),("bid","f8"),("ask","f8"),("flags","i8")])
    s.m[0]["tick_volume"]=2
    s.m[0]["spread"]=2
    assert compare(T,T+60,s.m[:1],ticks,.00001)==([],False)
    s.m[0]["tick_volume"]=3
    assert compare(T,T+60,s.m[:1],ticks,.00001)==([(T,"TICK_VOLUME")],False)
    ticks[0]["flags"]=4
    with pytest.raises(ValueError):
        compare(T,T+60,s.m[:1],ticks,.00001)


@pytest.mark.parametrize("code",[0,1,2])
def test_stale_service_rejected(monkeypatch,code):
    import paper_app
    from types import SimpleNamespace
    def query(args,**kwargs):
        status=f"Leap Indicator: 0\nStratum: 5\nSource: NTP\nLast Successful Sync Time: today\nLast Sync Error: {code}"
        return SimpleNamespace(returncode=0,stdout=status.encode() if "/verbose" in args else b"+0.01s "*3)
    monkeypatch.setattr(paper_app.subprocess,"run",query)
    assert paper_app.synchronized()==(code==0)

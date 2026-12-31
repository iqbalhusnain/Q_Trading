"""3F.5. All experiments use temporary synthetic observations."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"src"),str(ROOT/"scripts"),str(ROOT/"tests")]
from validation.reconnect_review import incidents, minute_check, compare_files
from validation.check_revision_packages import check_item
from test_mt5_finalization import Tape, KEY, NOW, DAY
from qtrading.paper.market_data.market_cache import open_cache, load
from qtrading.paper.market_data.readiness import digest
from qtrading.paper.history import Calendar, LastMarket
from qtrading.paper.runtime.engine import initialize, Runtime, LAB
from qtrading.paper.runtime.report import snapshot
from scripts.exercise_paper_runtime import seed, frame, CORE
from scripts.check_paper_account import verify
from tp_svr_replication import causal_spread


@pytest.mark.parametrize("fault",["symbol","date","volume","digest","state","identical"])
def test_review_rejects_wrong_binding(fault):
    item=dict(summary=dict(symbol="GBPCHF",date="2026-12-30",group="new"),
              candidate_series_digest="test",original=[1,2,1,2,1,20],replacement=[1,2,1,2,1,21])
    record=dict(file="GBPCHF-2026-12-30.json",state="PENDING",series_sha256="test")
    assert check_item(item,record)==("GBPCHF","2026-12-30")
    if fault in ("symbol","date"):
        item["summary"][fault]="wrong"
    elif fault=="volume":
        item["replacement"].pop()
    elif fault=="digest":
        record["series_sha256"]="wrong"
    elif fault=="state":
        record["state"]="AUTHORIZED"
    else:
        item["replacement"]=item["original"]
    with pytest.raises(ValueError):
        check_item(item,record)


@pytest.mark.parametrize("hour",[0,9,16,23])
def test_hidden_disconnect(tmp_path,hour):
    p=tmp_path/"20261230.log"
    p.write_text(f"{hour:02}:23:27.322 Network connection lost\n"
                 f"{hour:02}:24:00.013 Network terminal synchronized",encoding="utf-16-le")
    zone=timezone(timedelta(hours=5))
    t=datetime(2026,12,30,hour,22,tzinfo=zone)
    events=incidents([p],zone,t,t+timedelta(minutes=5))
    assert [v for _,v in events]==["LOSS","SYNC"]
    assert events[1][0]==t+timedelta(minutes=2,milliseconds=13)
    with pytest.raises(ValueError):
        incidents([],zone,t,t+timedelta(minutes=5))


def test_tick_conflicts():
    ticks=[dict(time_msc=t,bid=x,ask=x+.25) for t,x in [(1,2),(500,3)]]
    minute=dict(time=0,open=2,high=3,low=2,close=3,tick_volume=2,spread=25)
    assert minute_check(0,ticks,minute,.01)==[]
    assert minute_check(0,ticks,dict(minute,spread=0),.01)==["SPREAD"]
    assert minute_check(0,ticks,dict(minute,open=3,tick_volume=1),.01)==["OPEN","COUNT_DIFFERENCE"]
    assert minute_check(0,ticks,None,.01)==["NO_EVIDENCE"]
    assert minute_check(0,[],minute,.01)==["NO_EVIDENCE"]
    assert minute_check(0,ticks[::-1],minute,.01)==["INVALID_TIME"]
    assert minute_check(0,ticks,dict(minute,tick_volume=0),.01)==["INVALID_MINUTE"]
    ticks[0]["bid"]=math.nextafter(2,3)
    assert minute_check(0,ticks,minute,.01)==["INVALID_QUOTE"]
    assert minute_check(0,ticks,minute,.01,display_grid=True)==[]
    ticks[0]["bid"]=2.001
    assert minute_check(0,ticks,minute,.01,display_grid=True)==["INVALID_QUOTE"]


def test_closed_minute_inventory(tmp_path):
    raw=tmp_path/"snapshots"
    raw.mkdir()
    (tmp_path/"0").mkdir()
    np.savez(tmp_path/"0/EURUSD.npz",spec='{"point":0.00001}')
    bars=np.array([(0,1.,1.,1.,1.,0,1)],dtype=[("time","i8"),("open","f8"),("high","f8"),
                  ("low","f8"),("close","f8"),("spread","i8"),("tick_volume","i8")])
    ticks=np.array([(5,1.,1.00001)],dtype=[("time_msc","i8"),("bid","f8"),("ask","f8")])
    np.savez(raw/"EURUSD.npz",received=120,minutes=bars,ticks=ticks)
    rows=list(compare_files(raw,0,120))
    assert [v["raw"] for v in rows]==["SPREAD","NO_EVIDENCE"]
    with pytest.raises(ValueError,match="unconfirmed"):
        list(compare_files(raw,0,180))
    np.savez(raw/"EURUSD.npz",received=120,minutes=np.repeat(bars,2),ticks=ticks)
    with pytest.raises(ValueError,match="nonchronological"):
        list(compare_files(raw,0,120))


@pytest.mark.parametrize("field,value",[("tick_volume",3),("spread",0),("open",2.1),
                                        ("high",5),("low",.5),("close",3.1)])
def test_first_and_second_view_agreement_is_insufficient(field,value):
    with closing(open_cache(":memory:")) as db:
        tape=Tape()
        tape.rows[0][field]=value
        with pytest.raises(ValueError,match="PENDING_VALIDATION"):
            tape.sync(db)
        assert not load(db,KEY)


def test_coherent_metadata_conflict_and_no_automatic_correction():
    with closing(open_cache(":memory:")) as db:
        tape=Tape()
        tape.rows[0]["spread"]=tape.minute[0]["spread"]=0
        initial=tape.sync(db)
        tape.rows[0]["spread"]=tape.minute[0]["spread"]=5
        with pytest.raises(ValueError,match="REVISED_BAR"):
            tape.sync(db)
        assert load(db,KEY)==initial
        assert db.execute("select count(*) from revisions").fetchone()==(1,)


def test_volume_is_not_bound_by_five_field_digest():
    def result(volume):
        t=Tape()
        t.rows[0]["tick_volume"]=volume
        t.minute[0]["tick_volume"]=volume-1
        with closing(open_cache(":memory:")) as db:
            history=t.sync(db)
            assert max(history)==NOW-DAY
            return digest(history),db.execute(
                "select payload from candle_checks where state='FINALIZED'").fetchone()[0]
    a,b=result(2),result(3)
    assert a[0]==b[0] and a[1]!=b[1]


def test_fx_uses_close_not_spread():
    def fx(price,spread):
        market=LastMarket()
        market.update("2026-12-29",{"USDJPY":dict(bid=price,ask=price+spread),
                                   "EURJPY":dict(bid=162.,ask=162.1)})
        return market.decision("2026-12-30",["EURJPY"])[0]["EURJPY"]
    assert fx(150,0)==fx(150,.1)==1/150
    assert fx(151,.1)!=fx(150,.1)


def test_history_spread_imputation_changes_asks():
    def values(last):
        df=pd.DataFrame(dict(datetime=["2020-01-01","2020-01-02"],open=[2.,2.],high=[4.,4.],
                             low=[1.,1.],close=[3.,3.],spread=[10,last]))
        cal=Calendar({"EURUSD":df},{"EURUSD":.01},causal_spread)
        return [f("2020-01-02")["EURUSD"]["ask"] for f in (cal.opening,cal.closing)]
    assert values(0)==values(10)==[2.1,3.1]
    assert values(20)==[2.2,3.2]


def test_financial_perturbations(tmp_path):
    def run(change):
        path=tmp_path/change
        initialize(path,seed(CORE),"fixture",synthetic=True)
        with closing(Runtime(path)) as rt:
            for i in (600,601):
                op,end=frame(i)
                if change=="reference":
                    for key in op["references"]:
                        op["references"][key]*=1.001
                        end["closes"][key]["high"]*=1.1
                        end["closes"][key]["low"]*=.9
                if change=="quotes" and i==601:
                    for quotes in op["ticks"].values():
                        quotes[-1]["ask"]*=1.001
                if change=="mark" and i==601:
                    for bar in end["closes"].values():
                        bar["ask"]*=1.001
                rt.opening(**op)
                rt.completed(**end)
        result=snapshot(path)
        assert verify(path,LAB)["status"]=="PASS"
        return result
    base,ref,mark,quotes=map(run,["base","reference","mark","quotes"])
    def fills(r):
        return [(v["symbol"],v["price"]) for v in r["timing"]]
    def equity(r):
        return r["daily"][-1]["equity_usd"]
    assert len(fills(base))==2
    assert fills(base)==fills(ref)==fills(mark)
    assert fills(base)!=fills(quotes)
    assert equity(base)==equity(ref)>equity(mark)
    assert base["daily"][-1]["cash_usd"]==mark["daily"][-1]["cash_usd"]
    assert {x["side"] for x in base["positions"]}=={"long","short"}

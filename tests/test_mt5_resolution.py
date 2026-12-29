from pathlib import Path
import sys
from contextlib import closing
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"src"),str(ROOT/"scripts")]
from qtrading.paper.market_data import mt5_adapter as vendor
from qtrading.paper.market_data.market_cache import open_cache
from qtrading.paper.market_data.readiness import session_check, conversion, decision, record, digest
from test_mt5_market_data import feed, NOW


@pytest.mark.parametrize("offset,next_time,accepted",[(2,2,True),(2,1,False),(4,5,False),(1,400,False)])
def test_wait(feed,monkeypatch,offset,next_time,accepted):
    from types import SimpleNamespace
    feed.tick.time_msc = (NOW+offset)*1000
    times = iter([NOW,NOW,NOW+next_time])
    delays = []
    monkeypatch.setattr(vendor,"time",SimpleNamespace(time=lambda:next(times),sleep=delays.append))
    data,status = vendor.Adapter(feed).quote("X",None,60)
    assert (status=="READY")==accepted
    assert data["source_utc"]==NOW+offset
    assert delays == ([offset] if offset<=3 else [])


@pytest.mark.parametrize("field,value",[("contract",1),("point",.1),("digits",2),("tick_size",.005),
                                       ("minimum",.012),("maximum",0),("step",.03),("quote","CAD")])
def test_bad_metal(feed,field,value):
    spec=vendor.Adapter(feed).specification("XAUUSD")
    spec["tick_size"]=.001
    assert vendor.compatible("XAUUSD",spec)
    spec[field]=value
    assert not vendor.compatible("XAUUSD",spec)


def test_cold_and_incremental_calendar():
    t=NOW
    bars={t-i*86400:1 for i in range(1,92) if i%7 not in (1,2)}
    assert session_check(bars,t,t)=="COMPLETE"
    assert session_check(bars,t,t+86500)=="ROLLOVER_UNCONFIRMED"
    bars.pop(t-3*86400)
    assert session_check(bars,t,t).startswith("MISSING:")
    from qtrading.paper.market_data.market_cache import date
    assert session_check(bars,t,t,[str(date(t-3*86400))])=="COMPLETE"
    bars[t-3*86400+3600]=1
    assert session_check(bars,t,t)=="COMPLETE"
    assert session_check(bars,t,t+2*86400)=="STALE_OPENING"
    assert session_check(bars,t+1,t)=="NO_VALID_SUCCESSOR"


def test_independent_fx():
    row=dict(symbol="AUDJPY",opening="2026-12-28",opening_ts=NOW,last="2026-12-27")
    src=dict(row,symbol="USDJPY",compatible=True,_close=150,session_check="COMPLETE",
             warm=False,quote_status="STALE_QUOTE")
    res=conversion(row,{"USDJPY":src})
    assert res["_rate"]==1/150 and res["decision_fx"]==res["mark_fx"]=="OK"
    src["last"]=row["opening"]
    assert conversion(row,{"USDJPY":src})["decision_fx"]=="NOT_PRIOR"
    src["revisions"]=1
    assert conversion(row,{"USDJPY":src})["mark_fx"]=="DISPUTED_SOURCE"
    assert "_rate" not in conversion(row,{})


def test_revision_restart(tmp_path):
    bars={1:[2]}
    path=tmp_path/"private"
    with closing(open_cache(path)) as c:
        record(c,"x",bars,"candidate")
        with pytest.raises(ValueError):
            record(c,"x",bars,"operator","wrong")
    with closing(open_cache(path)) as c:
        assert decision(c,"x",bars)=="REVIEW_REQUIRED"
        record(c,"x",bars,"operator",digest(bars))
        assert decision(c,"x",{1:[2],2:[3]})=="APPROVED"
        assert decision(c,"x",{1:[4]})=="REVIEW_REQUIRED"

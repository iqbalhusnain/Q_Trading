"""Adversarial terminal snapshots at D1 rollover."""
from contextlib import closing
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from qtrading.paper.market_data.market_cache import open_cache, refresh, load

NOW=1800000000
DAY=86400
KEY="EURUSD|EURUSD"


def bar(t,**changes):
    return dict(dict(time=t,open=2.,high=4.,low=1.,close=3.,spread=5,tick_volume=2),**changes)


class Tape:
    def __init__(self):
        self.rows=[bar(NOW-DAY),bar(NOW)]
        self.minute=[bar(NOW-DAY,tick_volume=1),bar(NOW-60,tick_volume=1),bar(NOW)]
        self.other=None
        self.counts=[]

    def daily(self,name,n):
        self.counts.append(n)
        return self.other if self.other is not None and len(self.counts)%2==0 else self.rows

    def minutes(self,name,count):
        return self.minute

    def sync(self,c,at=NOW):
        return refresh(c,self,KEY,"EURUSD",.00001,at)


@pytest.fixture
def pair(tmp_path):
    with closing(open_cache(tmp_path/"feed")) as c:
        yield Tape(),c


def test_stale_after_successor(pair):
    f,c=pair
    f.rows[0]["close"]=2.5
    with pytest.raises(ValueError,match="PENDING_VALIDATION"):
        f.sync(c)
    assert not load(c,KEY)


def test_rollover_between_calls(pair):
    f,c=pair
    f.other=[*f.rows,bar(NOW+DAY)]
    with pytest.raises(ValueError,match="PENDING_VALIDATION"):
        f.sync(c,NOW+DAY)
    assert not load(c,KEY)


def test_historical_conflict_on_repeat(pair):
    f,c=pair
    f.other=[bar(NOW-DAY,spread=6),bar(NOW)]
    with pytest.raises(ValueError,match="PENDING_VALIDATION"):
        f.sync(c)
    assert not load(c,KEY)


def state(c):
    from qtrading.paper.market_data.market_cache import last_check
    return last_check(c,KEY)[0]


def test_normal_and_idempotent(pair):
    f,c=pair
    expected=f.sync(c)
    assert list(expected)==[NOW-DAY] and state(c)=="FINALIZED"
    assert f.counts[0]!=f.counts[1]
    changes=c.total_changes
    assert f.sync(c)==expected and changes==c.total_changes


def test_forming_never_consumed(pair):
    f,c=pair
    f.rows[-1].update(close=82,high=100)
    first=f.sync(c)
    f.rows[-1].update(close=1.5)
    assert first==f.sync(c) and NOW not in first


def test_before_successor(pair):
    f,c=pair
    f.sync(c)
    f.rows[-1]["close"]=2.8
    assert NOW not in f.sync(c,NOW+DAY)
    f.rows.append(bar(NOW+DAY))
    f.minute.extend([bar(NOW+DAY)])
    f.minute[-2]["close"]=2.8
    assert f.sync(c,NOW+DAY)[NOW][3]==2.8


@pytest.mark.parametrize("field,value",[("open",2.1),("close",2.2),("high",5),("low",.5),("spread",6)])
def test_dispute_retains_prospective_version(pair,field,value):
    f,c=pair
    original=f.sync(c)
    f.rows[0][field]=value
    for _ in range(2):
        with pytest.raises(ValueError,match="REVISED_BAR"):
            f.sync(c)
    assert load(c,KEY)==original and state(c)=="DISPUTED"
    assert c.execute("SELECT count(*) FROM revisions").fetchone()[0]==1


def test_multiple_revisions(pair):
    f,c=pair
    original=f.sync(c)
    for val in (2.9,2.8,2.7):
        f.rows[0]["close"]=val
        with pytest.raises(ValueError,match="REVISED_BAR"):
            f.sync(c)
    assert c.execute("SELECT count(*) FROM revisions").fetchone()[0]==3
    assert load(c,KEY)==original


@pytest.mark.parametrize("gap",[23,25,48,72,96])
def test_dst_weekend_and_holiday_boundaries(pair,gap):
    f,c=pair
    start=NOW-3600*gap
    f.rows[0]["time"]=f.minute[0]["time"]=start
    assert list(f.sync(c))==[start]


@pytest.mark.parametrize("seconds",[.001,3.6,86400])
def test_future_successor_clock(pair,seconds):
    f,c=pair
    with pytest.raises(ValueError,match="INVALID_BAR"):
        f.sync(c,NOW-seconds)
    assert not load(c,KEY)


@pytest.mark.parametrize("case",["missing","stale","tick_volume","high","close","spread"])
def test_minute_disagreement(pair,case):
    f,c=pair
    if case=="missing":
        f.minute=[]
    elif case=="stale":
        f.minute.pop()
    else:
        f.minute[-2][case]={"tick_volume":2,"high":6,"close":2.1,"spread":4}[case]
    with pytest.raises(ValueError,match="PENDING_VALIDATION"):
        f.sync(c)
    assert state(c)=="PENDING_VALIDATION" and not load(c,KEY)


@pytest.mark.parametrize("phase",["PENDING_VALIDATION","FINALIZED","DISPUTED"])
def test_restart(tmp_path,phase):
    path=tmp_path/"cache"
    f=Tape()
    with closing(open_cache(path)) as c:
        if phase=="PENDING_VALIDATION":
            def disconnected(*args):
                raise ConnectionError
            f.minutes=disconnected
            with pytest.raises(ConnectionError):
                f.sync(c)
        else:
            f.sync(c)
            if phase=="DISPUTED":
                f.rows[0]["spread"]=7
                with pytest.raises(ValueError,match="REVISED_BAR"):
                    f.sync(c)
    with closing(open_cache(path)) as c:
        assert state(c)==phase
        if phase!="DISPUTED":
            assert list(Tape().sync(c))==[NOW-DAY]
        else:
            assert c.execute("SELECT count(*) FROM revisions").fetchone()[0]==1
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"


def test_previous_approval(pair):
    from qtrading.paper.market_data.readiness import record,decision,digest
    f,c=pair
    original=f.sync(c)
    record(c,KEY,original,"pending")
    record(c,KEY,original,"mock decision",digest(original))
    assert decision(c,KEY,original)=="APPROVED"
    assert decision(c,KEY,{NOW-DAY:[1]})=="REVIEW_REQUIRED"


def test_fx_block():
    from qtrading.paper.market_data.readiness import conversion
    src=dict(compatible=True,session_check="COMPLETE",revisions=1)
    r=conversion(dict(symbol="EURCAD"),{"USDCAD":src})
    assert r["decision_fx"]==r["mark_fx"]=="DISPUTED_SOURCE"


def test_conflicting_symbol(pair):
    f,c=pair
    with pytest.raises(ValueError,match="INVALID_BAR"):
        refresh(c,f,KEY,"EURUSDm",.00001,NOW)


def test_missing_successor_witness(pair):
    f,c=pair
    f.sync(c)
    f.rows=[f.rows[0],bar(NOW+DAY)]
    with pytest.raises(ValueError,match="MISSING_SESSION"):
        f.sync(c,NOW+DAY)


def test_duplicate_stamp(pair):
    f,c=pair
    f.rows.append(bar(NOW))
    with pytest.raises(ValueError,match="INVALID_BAR"):
        f.sync(c)


def test_unaffected_control(pair):
    f,c=pair
    expected=f.sync(c)
    f.rows[0]["close"]=2
    with pytest.raises(ValueError,match="REVISED_BAR"):
        f.sync(c)
    assert refresh(c,Tape(),"GBPUSD|GBPUSD","GBPUSD",.00001,NOW)==expected


def test_pre_successor_tick(tmp_path):
    from test_mt5_market_data import Terminal,NOW as opening
    from qtrading.paper.market_data.mt5_adapter import Adapter
    from qtrading.paper.market_data.audit import inspect
    from types import SimpleNamespace
    t=Terminal()
    t.rows=[bar(opening-i*DAY,close=2+i*.0001) for i in range(650,-1,-1)]
    t.tick=SimpleNamespace(time_msc=(opening-1)*1000,bid=2,ask=3)
    with closing(open_cache(tmp_path/"feed")) as c:
        row,=inspect(Adapter(t),{"XAUUSD":.001},{"XAUUSD":100},{},opening,300,c,True)
        assert row["quote_status"]=="PRE_SESSION_QUOTE"


@pytest.mark.parametrize("delay,expected",[(10,2),(301,1)])
def test_delayed_confirmation_staggered(tmp_path,monkeypatch,delay,expected):
    from test_staggered_runtime import Tape as RuntimeTape
    a=RuntimeTape(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0),"XAUUSD":("EURUSD",0)})
    try:
        a.advance("EURUSD",601)
        assert a.poll()=="opened"
        a.advance("XAUUSD",601,1,status="PENDING_VALIDATION")
        a.rows["XAUUSD"]["session_check"]="NO_VALID_SUCCESSOR"
        assert a.poll()=="data hold"
        a.restart()
        a.t+=delay
        a.rows["XAUUSD"].update(status="READY",session_check="COMPLETE")
        assert a.poll()=="opened"
        assert a.result()["fills"]==expected
        if delay>=300:
            assert a.pending()["followups"][0]["misses"][0]["reason"]=="offline"
    finally:
        a.rt.close()


def test_full_audit_is_idempotent(pair):
    f,c=pair
    args=(c,f,KEY,"EURUSD",.00001,NOW,True)
    refresh(*args)
    initial=c.total_changes
    refresh(*args)
    assert c.total_changes==initial


def test_disputed_status_even_without_decision(tmp_path):
    from test_mt5_market_data import Terminal,NOW as opening
    from qtrading.paper.market_data.mt5_adapter import Adapter
    from qtrading.paper.market_data.audit import inspect
    from types import SimpleNamespace
    t=Terminal()
    t.rows=[bar(opening-i*DAY) for i in range(3,-1,-1)]
    t.tick=SimpleNamespace(time_msc=opening*1000,bid=2,ask=3)
    with closing(open_cache(tmp_path/"feed")) as c:
        args=(Adapter(t),{"XAUUSD":.001},{"XAUUSD":100},{},opening,300,c,True)
        inspect(*args)
        t.rows[-2]["close"]=2.5
        row,=inspect(*args)
        assert row["revision_block"] and row["revision"]=="DISPUTED"

import json
from pathlib import Path
import sqlite3
import sys
from contextlib import closing
from threading import Event

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from scripts.exercise_paper_runtime import frame, seed, CORE, DATES, run
from scripts.check_paper_account import verify
from qtrading.paper.runtime.engine import Runtime, LAB, INACTIVE, initialize, encode
from qtrading.paper.runtime.scheduler import Monitor, consume, POINTS
from qtrading.paper.runtime.report import snapshot
from qtrading.paper.recovery import RecoveryRequired, validate
from qtrading.paper.backup import snapshot as copy_db, restore


@pytest.fixture(scope="module")
def pending(tmp_path_factory):
    db=tmp_path_factory.mktemp("runtime")/"original.db"
    initialize(db,seed(CORE),"mock-v1",synthetic=True)
    with closing(Runtime(db)) as rt:
        op,end=frame(600)
        assert rt.opening(**op)=="ok"
        rt.completed(**end)
    assert len(snapshot(db)["pending"])==2
    return db


@pytest.fixture
def db(pending,tmp_path):
    target=tmp_path/"sim.db"
    copy_db(pending,target)
    return target


def test_locked_and_inactive(tmp_path):
    with pytest.raises(PermissionError):
        Monitor(tmp_path,mode="PAPER_ACTIVE")
    assert Monitor(tmp_path).poll()["status"]=="INACTIVE"
    assert not (tmp_path/"feed.sqlite").exists()


def test_initialization(tmp_path):
    data=seed(POINTS)
    path=tmp_path/"isolated.db"
    result=initialize(path,data,encode(data)[1])
    assert result["financial"]["fills"]==0 and result["balances"]["cash_usd"]==100000
    report=snapshot(path)
    assert not report["pending"] and not report["positions"] and not report["daily"]
    assert report["control"]["start_utc"] is None
    assert verify(path,INACTIVE)["status"]=="PASS"
    with pytest.raises(ValueError):
        Runtime(path)
    with pytest.raises(FileExistsError):
        initialize(path,data,encode(data)[1])


def test_quote_latency_and_duplicate(db):
    op,end=frame(601,delay=65)
    with closing(Runtime(db)) as rt:
        rt.opening(**op)
    with closing(Runtime(db)) as rt:
        assert rt.opening(**op)=="duplicate"
        rt.completed(**end)
        assert rt.completed(**end)=="duplicate"
    out=snapshot(db)
    assert {r["side"] for r in out["positions"]}=={"long","short"}
    for r in out["timing"]:
        assert r["latency_seconds"]==65 and r["difference"]!=0
        assert r["confirmed"]<=r["signal_observed"]<=r["decision"]<=r["first_quote"]<=r["executed"]
    assert verify(db,LAB)["fills"]==2


@pytest.mark.parametrize("reason",["shutdown","paused","invalid_fx","future","missing"])
def test_missed_entry(db,reason):
    op,end=frame(601)
    if reason=="shutdown":
        op["offline"]=True
    if reason=="invalid_fx":
        op["invalid_fx"]={"USDJPY"}
    if reason=="missing":
        op["ticks"]={}
    if reason=="future":
        for ticks in op["ticks"].values():
            ticks[-1]["source"]=DATES[601]+"T00:03:00Z"
    with closing(Runtime(db)) as rt:
        if reason=="paused":
            rt.control("pause")
        rt.opening(**op)
        rt.completed(**end)
        rt.control("resume")
    assert not snapshot(db)["positions"] and len(snapshot(db)["missed"])==2
    assert verify(db,LAB)["fills"]==0


def test_recovery_backup(db,tmp_path):
    op,end=frame(601)
    with closing(Runtime(db,tmp_path/"copies")) as rt:
        rt.opening(**op)
        rt.completed(**end)
    folder=next((tmp_path/"copies").glob("paper-*"))
    other=restore(folder,tmp_path/"new.db",LAB)
    assert verify(other,LAB)==verify(db,LAB)
    assert snapshot(db)["backup"]["body"]==folder.name


def test_disconnect_weekend_shutdown(db):
    rt=Runtime(db)
    consume(rt,[("weekend",{}),("disconnected",{}),("shutdown",{})],Event())
    assert snapshot(db)["incidents"][-1]["kind"]=="disconnected"
    assert verify(db,LAB)["fills"]==0


def test_emergency(db):
    with closing(Runtime(db)) as rt:
        rt.control("suspend")
    with closing(Runtime(db)) as rt:
        with pytest.raises(RecoveryRequired):
            rt.opening(**frame(601)[0])
        with pytest.raises(RecoveryRequired):
            rt.control("resume")


@pytest.mark.parametrize("sql",[
    "UPDATE daily_equity SET equity_usd=0",
    "UPDATE strategy_states SET state_json='{}'",
    "UPDATE runtime_seed SET checksum='bad'",
    "UPDATE positions SET quantity=10",
    "UPDATE fills SET execution_ts_utc='2000-01-01'",
])
def test_corruption_suspends(db,sql):
    with closing(Runtime(db)) as rt:
        rt.opening(**frame(601)[0])
    with closing(sqlite3.connect(db)) as c:
        assert c.execute(sql).rowcount
        c.commit()
    with pytest.raises(RecoveryRequired):
        Runtime(db)
    with closing(sqlite3.connect(db)) as c:
        assert c.execute("SELECT mode FROM runtime_control").fetchone()[0]=="RECOVERY_REQUIRED"
        assert c.execute("SELECT count(*) FROM runtime_events WHERE kind='discrepancy'").fetchone()[0]


def test_timing_tamper(db):
    with closing(Runtime(db)) as rt:
        rt.opening(**frame(601)[0])
    with closing(sqlite3.connect(db)) as c:
        body=json.loads(c.execute("SELECT raw FROM runtime_open").fetchone()[0])
        body["timing"][0]["price"]+=1
        c.execute("UPDATE runtime_open SET raw=?,checksum=?",encode(body))
        c.commit()
    with pytest.raises(ValueError,match="runtime timing"):
        verify(db,LAB)


def test_end_to_end(tmp_path):
    folder=tmp_path/"run"
    run(folder)
    db=folder/"continued.db"
    result=validate(db,LAB)["financial"]
    assert result["instruments"]==28 and result["daily_valuations"]==70
    assert result["flipped_parents"] and result["open_positions"]==0
    assert result["max_error_usd"]<=1e-6
    assert any(m.get("exit_due") for m in snapshot(db)["missed"])

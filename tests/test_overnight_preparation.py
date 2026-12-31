"""Only disposable databases and in-process market tapes. No MT5 connection."""
import ast
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(ROOT/"scripts"), str(ROOT/"tests")]
from validation.analyze_rollover import analyze, valid_quote
from validation.rollover_3f4 import observe
from test_mt5_finalization import Tape, NOW, DAY, bar, KEY
from test_staggered_runtime import Tape as Bridge
from qtrading.paper.market_data.market_cache import open_cache, load, last_check
from qtrading.paper.runtime.bridge import eligible
from qtrading.paper.runtime.scheduler import POINTS
from qtrading.paper.market_data.mt5_adapter import Adapter


class Archive(Tape):
    def sample(self, name, age):
        return dict(source_utc=self.at, ingestion_utc=self.at, request_utc=self.at,
                    bid=2., ask=2.1, valid=True), "READY"

    def specification(self, name):
        return dict(base="EUR", quote="USD", point=.00001, tick_size=.00001,
                    digits=5, contract=100000, minimum=.01, maximum=100, step=.01)


def recording(folder, monkeypatch, delay=5):
    api = Archive()
    rows = []
    with monkeypatch.context() as m:
        m.setattr("time.time", lambda: api.at)
        for i, offset in enumerate([-5, 1, delay, 3610]):
            api.at = NOW+offset
            if i == 0:
                api.rows.insert(0, bar(NOW-2*DAY))
                api.rows.pop()
                api.minute.insert(0, bar(NOW-2*DAY))
            if i == 1:
                api.rows.append(bar(NOW))
            with closing(open_cache(folder/"diagnostic.sqlite")) as db:
                r = observe(api, db, "EURUSD", "EURUSD")
            if i == 1:
                r["transition"] = True
            rows.append(dict(utc=api.at, observations=[r], connected=True, clock_ok=True))
    return rows


def result(folder, rows):
    (folder/"samples.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    return analyze(folder, ["EURUSD"])


@pytest.mark.parametrize("seconds", [5, 299, 300, 301])
def test_observed_window(tmp_path, monkeypatch, seconds):
    data = result(tmp_path, recording(tmp_path, monkeypatch, seconds))
    event, = data["events"]
    assert event["confirmation_s"] == 1
    assert event["remaining_s"] == 300-seconds
    assert ("WINDOW_EXPIRED" in event["issues"]) == (seconds >= 300)
    assert event["finalizations"] == 1 and event["repeats"] == 2
    assert data["max_sample_gap_s"] > 300


@pytest.mark.parametrize("field,value", [
    ("valid",False), ("ask",1), ("bid",0), ("source_utc",NOW+6),
    ("source_utc",NOW-1), ("request_utc",NOW), ("ask",float("inf"))])
def test_invalid_timing_or_quote(field,value):
    tick=dict(valid=True, request_utc=NOW+4, ingestion_utc=NOW+5, source_utc=NOW+3, bid=2, ask=3)
    assert valid_quote(tick,NOW,NOW+1)
    tick[field]=value
    assert not valid_quote(tick,NOW,NOW+1)


def test_no_invented_successor(tmp_path,monkeypatch):
    rows = recording(tmp_path,monkeypatch)
    data = result(tmp_path,rows[1:])
    assert not data["events"]


def test_pending_and_clock(tmp_path,monkeypatch):
    rows = recording(tmp_path,monkeypatch)
    rows[1]["observations"][0]["hold"]="PENDING_VALIDATION"
    rows[2]["clock_ok"]=False
    data = result(tmp_path,rows)
    event, = data["events"]
    assert event["confirmation_s"] == 5
    assert "CLOCK_UNVERIFIED_AT_CONFIRMATION" in event["issues"]
    assert event["remaining_s"] < 0 and data["clock_failed"]==1


def test_duplicate_and_corrupt_journal(tmp_path,monkeypatch):
    rows = recording(tmp_path,monkeypatch)
    rows[2]["observations"] *= 2
    with closing(sqlite3.connect(tmp_path/"diagnostic.sqlite")) as db, db:
        db.execute("INSERT INTO candle_checks SELECT NULL,symbol,stamp,successor,state,observed,"
                   "recorded,payload,reason FROM candle_checks WHERE successor=? AND state='FINALIZED'", (NOW,))
        db.execute("UPDATE completed_d1 SET payload='[]' WHERE stamp=?",(NOW-DAY,))
        db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",(KEY,NOW-DAY,"[]","[1]",NOW+6))
    data = result(tmp_path, rows)
    assert data["anomalies"]["EURUSD missing_or_duplicate"]==1
    assert {"MISSING_OR_DUPLICATE_FINALIZATION","DISPUTED","JOURNAL_MISMATCH"} <= set(data["events"][0]["issues"])


def test_order_missing_and_disconnect(tmp_path,monkeypatch):
    rows=recording(tmp_path,monkeypatch)
    rows[2].update(connected=False,observations=[])
    data=result(tmp_path,rows+[rows[0]])
    assert data["disconnected"]==1
    assert data["anomalies"]["EURUSD regressed_witness"]==1
    assert data["anomalies"]["non_increasing_sample"]==1


def test_interrupted_market_insert(tmp_path):
    path=tmp_path/"feed.sqlite"
    code="""
import os,sys
sys.path[:0]=['tests','src']
from test_mt5_finalization import Tape,open_cache
c=open_cache(sys.argv[1])
c.create_function('interrupt_insert',0,lambda: os._exit(73))
c.execute('CREATE TEMP TRIGGER halt AFTER INSERT ON completed_d1 BEGIN SELECT interrupt_insert(); END')
Tape().sync(c)
"""
    child=subprocess.run([sys.executable,"-c",code,str(path)],cwd=ROOT,timeout=45)
    assert child.returncode==73
    with closing(open_cache(path)) as db:
        assert not load(db,KEY)
        assert last_check(db,KEY)[0]=="PENDING_VALIDATION"
        assert db.execute("pragma integrity_check").fetchone()==("ok",)
        tape=Tape()
        assert tape.sync(db)==tape.sync(db)
        assert db.execute("select count(*) from completed_d1").fetchone()==(1,)


def test_travel_across_multiple_sessions(tmp_path,monkeypatch):
    a=Bridge(tmp_path,monkeypatch,{"EURUSD":("EURUSD",0)})
    try:
        for i in range(601,607):
            a.advance("EURUSD",i)
        a.restart()
        a.poll()
        assert a.result()["fills"]==0
        assert a.result()["daily_valuations"]==6
        a.restart()
        a.poll()
        assert a.result()["fills"]==0
        assert a.result()["daily_valuations"]==6
    finally:
        a.rt.close()


def test_reachable_terminal_boundary():
    paths = list((ROOT/"src/qtrading/paper").rglob("*.py"))
    paths += [ROOT/p for p in ("scripts/paper_app.py","scripts/record_mt5_rollover.py",
                               "validation/rollover_3f4.py","validation/analyze_rollover.py")]
    for path in paths:
        tree=ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node,ast.Import) and any(a.name=="MetaTrader5" for a in node.names):
                assert path.name=="mt5_adapter.py"
            if isinstance(node,ast.ImportFrom):
                assert node.module!="MetaTrader5"
            if isinstance(node,ast.Attribute):
                assert node.attr not in {"order_send","order_check","positions_get","login",
                                          "orders_get","TRADE_ACTION_REMOVE","TRADE_ACTION_SLTP"}
    assert not any(hasattr(Adapter,k) for k in ("order_send","login","order_check","dispatch"))


@pytest.mark.parametrize("key,bad", [("decision_fx","MISSING_FX"),("mark_fx","DISPUTED_SOURCE"),
                                     ("revision_block",True),("source_utc",10),("source_utc",-500),
                                     ("status","PENDING_VALIDATION"),("compatible",False)])
def test_gate_refuses_one_invalid_observation(key,bad):
    samples=[dict(status="CONNECTED",observed=f"1970-01-01T00:00:0{i}Z",instruments=[
        dict(symbol=s,broker=s,history_digest="stable",status="READY",compatible=True,warm=True,
             session_check="COMPLETE",revision_block=False,source_utc=0,decision_fx="OK",mark_fx="OK",
             revision="APPROVED") for s in POINTS]) for i in (1,2,3)]
    assert eligible(samples,True,True,4)
    samples[1]["instruments"][0][key]=bad
    assert not eligible(samples,True,True,4)


def test_review_overlap(tmp_path,monkeypatch):
    rows=recording(tmp_path,monkeypatch)
    result(tmp_path,rows)
    ref=tmp_path/"old"
    with closing(sqlite3.connect(tmp_path/"diagnostic.sqlite")) as current, closing(sqlite3.connect(ref)) as old:
        current.backup(old)
        with old:
            old.execute("UPDATE completed_d1 SET payload='[]' WHERE stamp=?",(NOW-DAY,))
    comparison=analyze(tmp_path,["EURUSD"],ref)["reference_overlap"][0]
    assert len(comparison["changed"])==1
    assert comparison["matched_keys"]==2


def test_interrupted_confirmation_no_fill(tmp_path,monkeypatch):
    rows=recording(tmp_path,monkeypatch)
    for r in rows[1:]:
        r["observations"][0]["hold"]="PENDING_VALIDATION"
    event,=result(tmp_path,rows)["events"]
    assert event["first_qualifying_quote"] is None
    assert "NO_CONFIRMED_SAMPLE" in event["issues"]


@pytest.mark.parametrize("symbol,shift,due", [("EURUSD",0,621),("XAUUSD",20,614)])
def test_travel_missed_liquidation_or_flip(tmp_path,monkeypatch,symbol,shift,due):
    from qtrading.paper.runtime.report import snapshot
    from scripts.exercise_paper_runtime import DATES
    a=Bridge(tmp_path,monkeypatch,{symbol:(symbol,shift)})
    try:
        for i in range(601,due):
            a.advance(symbol,i)
            a.poll()
        assert a.result()["open_positions"]==1
        for i in range(due,due+4):
            a.advance(symbol,i)
        a.restart()
        a.poll()
        a.restart()
        a.poll()
        report=a.result()
        assert report["open_positions"]==0
        assert report["flipped_parents"]==0
        assert report["fills"]==2 and report["max_error_usd"]<=1e-6
        out=snapshot(a.path)
        assert any(m.get("exit_due") for m in out["missed"])
        assert out["timing"][-1]["executed"][:10]==DATES[due+3]
        assert out["timing"][-1]["scheduled"][:10]==DATES[due]
    finally:
        a.rt.close()


def test_approval_lost_and_damaged_release(tmp_path,monkeypatch):
    import paper_app
    monkeypatch.setattr(paper_app,"ROOT",tmp_path)
    assert not paper_app.qualified()
    result=tmp_path/"results/paper_trading_3f5_remediation/acceptance_summary.json"
    result.parent.mkdir(parents=True)
    result.write_text(json.dumps(dict(engineering="PASS",build="broken",tests=1,passed=1,browser_failed=0)))
    assert not paper_app.qualified()

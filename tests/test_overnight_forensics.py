"""Rollover source changes and session-scoped reporting, using local fixtures."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(ROOT/"scripts"), str(ROOT/"tests")]
from test_overnight_preparation import recording, result
from test_mt5_finalization import DAY, KEY, NOW, Tape, bar
from qtrading.paper.market_data.market_cache import load, open_cache


def test_older_dispute_is_reported_separately(tmp_path, monkeypatch):
    rows = recording(tmp_path, monkeypatch)
    with closing(sqlite3.connect(tmp_path/"diagnostic.sqlite")) as db, db:
        db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)", (KEY,NOW-2*DAY,"[]","[1]",NOW+7))
    report = result(tmp_path, rows)
    event, = report["events"]
    assert len(report["revisions"]) == 1
    assert "DISPUTED" not in event["issues"]
    assert "OTHER_SESSION_DISPUTE" in event["issues"]


@pytest.mark.parametrize("audit", [False, True])
def test_volume_only_conflict_after_finalization(tmp_path, audit):
    tape = Tape()
    path = tmp_path/"cache"
    with closing(open_cache(path)) as db:
        original = tape.sync(db)
    tape.rows[0]["tick_volume"] += 1
    tape.minute[0]["tick_volume"] += 1
    from qtrading.paper.market_data.market_cache import refresh
    for _ in range(2):
        with closing(open_cache(path)) as db:
            with pytest.raises(ValueError, match="REVISED_BAR"):
                refresh(db,tape,KEY,"EURUSD",.00001,NOW+30,audit=audit)
            assert load(db,KEY)==original
            prior, current = db.execute("SELECT old,new FROM revisions").fetchone()
            assert json.loads(prior)==original[NOW-DAY]+[2]
            assert json.loads(current)==original[NOW-DAY]+[3]
            assert db.execute("SELECT count(*) FROM revisions").fetchone()==(1,)


def test_prior_volume_conflict_in_repeat(tmp_path):
    tape = Tape()
    with closing(open_cache(tmp_path/"cache")) as db:
        original=tape.sync(db)
        tape.rows.append(bar(NOW+DAY))
        tape.minute.append(bar(NOW+DAY))
        tape.other=[dict(tape.rows[0],tick_volume=3), *tape.rows[1:]]
        with pytest.raises(ValueError, match="REVISED_BAR"):
            tape.sync(db,NOW+DAY)
        assert load(db,KEY)==original


def test_both_sessions_preserved_and_current_attributed(tmp_path,monkeypatch):
    rows=recording(tmp_path,monkeypatch)
    with closing(sqlite3.connect(tmp_path/"diagnostic.sqlite")) as db, db:
        for t in [NOW-DAY,NOW-2*DAY]:
            db.execute("INSERT INTO revisions VALUES (?,?,?,?,?)",(KEY,t,"[]","[1]",NOW+7))
    report=result(tmp_path,rows)
    assert len(report["revisions"])==2
    assert {"DISPUTED","OTHER_SESSION_DISPUTE"}<=set(report["events"][0]["issues"])


def test_unchanged_volume_and_forming_volume_ignored(tmp_path):
    tape=Tape()
    with closing(open_cache(tmp_path/"cache")) as db:
        original=tape.sync(db)
        tape.rows[-1]["tick_volume"]+=3
        assert tape.sync(db)==original
        assert not db.execute("select * from revisions").fetchall()


def test_volume_of_earlier_member_of_catchup_batch(tmp_path):
    tape=Tape()
    with closing(open_cache(tmp_path/"cache")) as db:
        tape.sync(db)
        tape.rows.extend([bar(NOW+DAY),bar(NOW+2*DAY)])
        tape.minute.extend(tape.rows[-2:])
        before=tape.sync(db,NOW+2*DAY)
        tape.rows[1]["tick_volume"]+=1
        with pytest.raises(ValueError,match="REVISED_BAR"):
            tape.sync(db,NOW+2*DAY)
        assert load(db,KEY)==before
        assert db.execute("select stamp from revisions").fetchall()==[(NOW,)]

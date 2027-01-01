"""Only disposable feeds. No real approval or prospective accounts."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from validation import initialization_3f6 as promote
from qtrading.paper.market_data.readiness import feed_session_check
from qtrading.paper.recovery import RecoveryRequired, writer


def create(path, value):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE sample(value)")
        db.execute("INSERT INTO sample VALUES(?)",(value,))


@pytest.fixture
def fixture(tmp_path):
    live, original, stage = [tmp_path/name for name in ("feed.sqlite","old.db","new.db")]
    create(live,1)
    create(original,1)
    create(stage,2)
    return live, original, stage


def value(path):
    with closing(promote.connect(path)) as db:
        return db.execute("SELECT value FROM sample").fetchone()[0]


def swap(files, validate=lambda a,b: None):
    live, old, stage = files
    return promote._publish(live.parent, old, promote.fingerprint(old),
                            stage, promote.fingerprint(stage), validate)


def test_publication_rollback_and_restart(fixture):
    live, old, stage = fixture
    assert swap(fixture) == promote.fingerprint(live)
    assert [value(p) for p in fixture] == [2,1,2]
    with pytest.raises(ValueError, match="changed"):
        swap(fixture)
    swap((live,stage,old))
    assert [value(p) for p in fixture] == [1,1,2]


@pytest.mark.parametrize("guard", ["console","activation","monitor"])
def test_writer_must_be_absent(fixture,guard):
    with writer(fixture[0].parent/guard), pytest.raises(RecoveryRequired):
        swap(fixture)
    assert value(fixture[0]) == 1


@pytest.mark.parametrize("failure",["account","delta","verification","rename","checksum"])
def test_failure_leaves_feed_intact(fixture, failure, monkeypatch):
    live, old, stage = fixture
    def fail(*args):
        raise OSError("interrupted")
    if failure=="account":
        (live.parent/"paper.db").touch()
    if failure=="rename":
        monkeypatch.setattr(promote.os,"replace",fail)
    if failure=="delta":
        with closing(sqlite3.connect(live)) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("UPDATE sample SET value=3")
    with pytest.raises((OSError,ValueError)):
        if failure=="checksum":
            promote._publish(live.parent,old,"changed",stage,promote.fingerprint(stage),fail)
        else:
            swap(fixture,fail if failure=="verification" else lambda a,b: None)
    assert value(live) == (3 if failure=="delta" else 1)
    assert value(old)==1


@pytest.mark.parametrize("symbol,hour",[("EURUSD",22),("XAUUSD",23),("XAGUSD",23)])
def test_only_confirmed_holiday_after_reopen(symbol,hour):
    opening=int(datetime(2027,1,3,tzinfo=timezone.utc).timestamp())
    start=opening+hour*3600+300
    # Recurring Sunday to Friday D1 slots. Friday Jan 1 was closed.
    bars={opening-i*86400:1 for i in range(3,92) if i%7!=1}
    check=lambda t,bound: feed_session_check(bars,opening,t,symbol,bound)
    assert check(start-1,True)=="MISSING:2027-01-01"
    assert check(start,False)=="MISSING:2027-01-01"
    assert check(start,True)=="COMPLETE"
    assert check(start+86400,True)=="STALE_OPENING"
    del bars[opening-4*86400]
    assert check(start,True)=="MISSING:2026-12-30"
    del bars[opening-3*86400]
    assert "2027-01-01" in check(start,True)


def test_dec31_cannot_finalize_during_closure():
    t=int(datetime(2026,12,31,tzinfo=timezone.utc).timestamp())
    bars={t-i*86400:1 for i in range(1,92)}
    assert feed_session_check(bars,t,t+27*3600,"EURUSD",True)=="ROLLOVER_UNCONFIRMED"

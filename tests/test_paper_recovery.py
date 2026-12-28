"""All destructive probes operate on private pytest copies."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "scripts")]
from scripts.exercise_recovery import fixture, launch, reconcile
from scripts.replay_paper_account import RUN, replay
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.backup import backup, restore, snapshot, checksum
from qtrading.paper.database import refresh_writer_lock, recover_stale_writer_lock, open_database
from qtrading.paper.recovery import validate, RecoveryRequired


@pytest.fixture(scope="module")
def prefix(tmp_path_factory):
    path = tmp_path_factory.mktemp("account") / "prefix.db"
    replay(fixture(), path, stop=603)
    return path


@pytest.fixture
def db(prefix, tmp_path):
    path = tmp_path / "test.db"
    snapshot(prefix, path)
    return path


SQL = {
    "table": "DROP TABLE daily_equity",
    "column": "ALTER TABLE positions RENAME COLUMN quantity TO broken",
    "schema": "UPDATE db_metadata SET value='7' WHERE key='schema_version'",
    "foreign_key": "UPDATE positions SET account_run_id='absent'",
    "identity": "UPDATE account_runs SET account_run_id='other'",
    "capital": "UPDATE account_runs SET initial_equity_usd=1",
    "strategy": "UPDATE account_runs SET strategy_version='future'",
    "missing_input": "DELETE FROM session_inputs WHERE bar=50",
    "checksum": "UPDATE session_inputs SET checksum='broken' WHERE bar=51",
    "financial": "UPDATE fills SET qty=qty+1",
    "state": "UPDATE strategy_states SET state_json=json_set(state_json,'$.state.position_qty',99)",
    "marker": "INSERT INTO account_config VALUES ('history_c','partial_flip','{}','now')",
    "order": "UPDATE orders SET status='PENDING'",
    "seal": "UPDATE recovery_checkpoint SET digest='wrong'",
}


@pytest.mark.parametrize("case", [*SQL, "header", "truncate", "page", "wal"])
def test_corrupt(db, case):
    if case in SQL:
        with closing(sqlite3.connect(db)) as c:
            c.execute(SQL[case])
            c.commit()
    elif case == "wal":
        Path(str(db)+"-wal").write_bytes(b"unexpected" * 10)
    else:
        with db.open("r+b") as f:
            if case == "truncate":
                f.truncate(4200)
            else:
                f.seek(0 if case == "header" else 4096)
                f.write(b"!" * 128)
    before = checksum(db)
    with pytest.raises(RecoveryRequired, match="RECOVERY_REQUIRED") as err:
        replay(fixture(), db, resume=True)
    print(str(err.value).split(".db: ")[-1])
    assert checksum(db) == before


def test_resume_missing(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(RecoveryRequired):
        replay(fixture(), path, resume=True)
    assert not path.exists()


def test_changed_input(db):
    c = fixture()
    c.data["EURUSD"][0][100, 3] *= 1.1
    with pytest.raises(RecoveryRequired, match="changed historical"):
        replay(c, db, resume=True)


def test_backup_empty(tmp_path):
    db = tmp_path / "empty.db"
    a = PortfolioAccount.create(db, account_run_id=RUN, environment="HISTORICAL_REPLAY",
        strategy_version="C_v1_frozen", research_protocol_version="PAPER_TRADING_PROTOCOL_V1")
    a.close()
    folder = backup(db, tmp_path / "snap", RUN)
    assert validate(restore(folder, tmp_path / "new.db", RUN), RUN)["financial"]["fills"] == 0


@pytest.mark.parametrize("case", ["corrupted", "incomplete", "incompatible", "overwrite"])
def test_backup_reject(db, tmp_path, case):
    folder = backup(db, tmp_path / "snap", RUN)
    target = tmp_path / "copy.db"
    if case == "corrupted":
        (folder / "account.db").write_bytes(b"bad")
    if case == "incomplete":
        (folder / "manifest.json").unlink()
    with pytest.raises(RecoveryRequired):
        restore(folder, db if case == "overwrite" else target, "other" if case == "incompatible" else RUN)
    assert not target.exists()


def test_backup_pending(tmp_path):
    db = tmp_path / "pending.db"
    replay(fixture(), db, stop=601)
    with closing(sqlite3.connect(db)) as c:
        assert any(json.loads(r[0])["state"]["pending_actions"] for r in c.execute("SELECT state_json FROM strategy_states"))
    folder = backup(db, tmp_path / "snap", RUN)
    restored = restore(folder, tmp_path / "continued.db", RUN)
    for path in (db, restored):
        replay(fixture(), path, resume=True)
    assert reconcile(db, restored)["discrepancy"] == 0


def test_backup_partial(db, tmp_path):
    launch(db, "partial_commit")
    folder = backup(db, tmp_path / "snap", RUN)
    restored = restore(folder, tmp_path / "continued.db", RUN)
    assert validate(restored, RUN)["partial_flip"]
    replay(fixture(), restored, resume=True)
    assert not validate(restored, RUN)["partial_flip"]


def test_backup_retention(db, tmp_path):
    root = tmp_path / "snap"
    first = backup(db, root, RUN)
    latest = backup(db, root, RUN, (0, 0, 0))
    assert not first.exists() and latest.exists()


def test_backup_active(db, tmp_path):
    def paused():
        folder = backup(db, tmp_path / "snap", RUN)
        assert validate(folder / "account.db", RUN)["financial"]["open_positions"] > 0
    launch(db, "session_inputs", paused=paused)


def test_writer_process(db):
    owner = []
    def paused():
        with closing(open_database(db)) as c:
            owner.append(c.execute("SELECT owner FROM writer_locks").fetchone()[0])
            assert not recover_stale_writer_lock(c, account_run_id=RUN, ttl_seconds=-1)
        with pytest.raises(RecoveryRequired, match="active account writer"):
            PortfolioAccount.open(db, account_run_id=RUN)
        subprocess.run([sys.executable, str(ROOT / "scripts/check_paper_recovery.py"),
                        "--db", str(db), "--account-run-id", RUN], check=True)
    launch(db, "daily_commit", paused=paused)
    a = PortfolioAccount.open(db, account_run_id=RUN)
    assert owner[0] != a.owner
    a.close()


def test_writer_renewal(db):
    a = PortfolioAccount.open(db, account_run_id=RUN)
    a.conn.execute("UPDATE writer_locks SET heartbeat_utc='old'")
    refresh_writer_lock(a.conn, account_run_id=RUN, owner=a.owner)
    assert a.conn.execute("SELECT heartbeat_utc FROM writer_locks").fetchone()[0] != "old"
    a.close()


def test_writer_lost(db):
    a = PortfolioAccount.open(db, account_run_id=RUN)
    with closing(sqlite3.connect(db)) as other:
        other.execute("UPDATE writer_locks SET owner='changed'")
        other.commit()
    with pytest.raises(sqlite3.IntegrityError, match="ownership lost"):
        a.conn.execute("DELETE FROM positions")
    with pytest.raises(RuntimeError):
        refresh_writer_lock(a.conn, account_run_id=RUN, owner=a.owner)
    a.close()


def test_missing_momentum_sleeve(db, monkeypatch):
    from qtrading.paper.history import HistoricalCoordinator
    execute = HistoricalCoordinator._execute_action

    def lose_sleeve(self, action, **kwargs):
        result = execute(self, action, **kwargs)
        if action.is_flip_close:
            del self.account.sleeves[action.symbol, action.parent_id]
        return result

    monkeypatch.setattr(HistoricalCoordinator, "_execute_action", lose_sleeve)
    with pytest.raises(RecoveryRequired, match="momentum sleeve"):
        replay(fixture(), db, resume=True)
    assert validate(db, RUN)["financial"]["daily_valuations"] == 634


@pytest.mark.parametrize("damage", ["missing", "allocation"])
def test_partial_quarantine(db, monkeypatch, damage):
    from qtrading.paper.history import HistoricalCoordinator
    launch(db, "partial_commit")
    before = validate(db, RUN)
    assert before["partial_flip"]
    old = HistoricalCoordinator.restore_history

    def damaged(self, market):
        count = old(self, market)
        if damage == "missing":
            self.account.sleeves.clear()
        else:
            for sleeve in self.account.sleeves.values():
                sleeve.initial_allocated_usd = 1
        return count

    with monkeypatch.context() as patch:
        patch.setattr(HistoricalCoordinator, "restore_history", damaged)
        with pytest.raises(RecoveryRequired, match="momentum sleeve"):
            replay(fixture(), db, resume=True)
    for _ in range(2):
        with pytest.raises(RecoveryRequired, match="quarantine"):
            replay(fixture(), db, resume=True)
        assert validate(db, RUN)["balances"] == before["balances"]
        with closing(sqlite3.connect(db)) as c:
            assert c.execute("SELECT category,resolution_status FROM accounting_incidents").fetchall() == [
                ("momentum_quarantine", "blocked")]
            assert c.execute("SELECT count(*) FROM fills").fetchone()[0] == before["financial"]["fills"]
    from qtrading.paper.recovery import reconcile_sleeve
    from qtrading.paper.portfolio import PortfolioCoordinator
    a = PortfolioAccount.open(db, account_run_id=RUN)
    coord = PortfolioCoordinator(a)
    for _ in range(2):
        with pytest.raises(RecoveryRequired, match="quarantine"):
            coord.on_open("XAUUSD", fixture().opening(fixture().dates[634])["XAUUSD"])
    a.close()
    identity, = validate(db, RUN)["quarantined"]
    reconcile_sleeve(db, RUN, identity, fixture())
    replay(fixture(), db, resume=True)
    assert not validate(db, RUN)["quarantined"]

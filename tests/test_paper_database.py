import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.database import (
    initialize_database, open_database, apply_migrations, get_schema_version, integrity_check,
    transaction, close_database, register_account_run, acquire_writer_lock, release_writer_lock,
    recover_stale_writer_lock, ensure_instrument, stage_order, record_fill, record_incident, record_processed_event,
)


def _mkdb(tmp_path, name='t.db', env='SYNTHETIC_TEST'):
    p = tmp_path / name
    conn = initialize_database(p, env)
    return p, conn


def test_fresh_database_creation(tmp_path):
    p, conn = _mkdb(tmp_path)
    assert p.exists()
    assert get_schema_version(conn) == 4
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    for t in ['schema_migrations','account_runs','account_config','instruments','market_observations','signals','strategy_states','parent_trades','pending_actions','orders','fills','positions','cash_ledger','fx_observations','position_marks','daily_equity','accounting_incidents','processed_events','reconciliation_results','application_heartbeats','writer_locks','db_metadata']:
        assert t in tables
    close_database(conn)


def test_repeated_initialization_without_data_loss(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    close_database(conn)
    conn2 = initialize_database(p, 'SYNTHETIC_TEST')
    assert get_schema_version(conn2) == 4
    n = conn2.execute("SELECT COUNT(*) FROM orders WHERE account_run_id='run1'").fetchone()[0]
    assert n == 1
    close_database(conn2)


def test_migration_idempotency(tmp_path):
    p, conn = _mkdb(tmp_path)
    v1 = get_schema_version(conn)
    v2 = apply_migrations(conn)
    v3 = apply_migrations(conn)
    assert v1 == v2 == v3 == 4
    rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    assert [r[0] for r in rows] == [1, 2, 3, 4]
    close_database(conn)


def test_failed_migration_rollback(tmp_path):
    p = tmp_path / 'bad.db'
    conn = sqlite3.connect(str(p))
    conn.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at_utc TEXT)")
    conn.commit()
    conn.close()
    conn = open_database(p)
    try:
        with transaction(conn):
            conn.execute("INSERT INTO schema_migrations(version,name,applied_at_utc) VALUES (1,'x','now')")
            conn.execute("CREATE TABLE ok_t(x INT)")
            raise RuntimeError('boom')
    except RuntimeError:
        pass
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert 'ok_t' not in tables
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
    close_database(conn)


def test_schema_version_verification(tmp_path):
    p, conn = _mkdb(tmp_path)
    assert get_schema_version(conn) == 4
    row = conn.execute("SELECT value FROM db_metadata WHERE key='schema_version'").fetchone()
    assert row[0] == '4'
    close_database(conn)


def test_foreign_key_enforcement(tmp_path):
    p, conn = _mkdb(tmp_path)
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert fk == 1
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO orders(account_run_id,order_id,symbol,side,qty,bar,parent_id,action,status,created_at_utc) VALUES ('missing','O1','EURUSD','buy',1,1,1,'entry','PENDING','now')")
    close_database(conn)


def test_transaction_rollback(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    try:
        with transaction(conn):
            conn.execute("INSERT INTO orders(account_run_id,order_id,symbol,side,qty,bar,parent_id,action,status,created_at_utc) VALUES ('run1','O1','EURUSD','buy',1,1,1,'entry','PENDING','now')")
            raise RuntimeError('fail')
    except RuntimeError:
        pass
    n = conn.execute("SELECT COUNT(*) FROM orders WHERE account_run_id='run1'").fetchone()[0]
    assert n == 0
    close_database(conn)


def test_close_and_reopen(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    close_database(conn)
    conn2 = open_database(p)
    assert conn2.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    row = conn2.execute("SELECT order_id,status FROM orders WHERE account_run_id='run1'").fetchone()
    assert row['order_id'] == 'O1' and row['status'] == 'PENDING'
    close_database(conn2)


def test_account_run_isolation(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    register_account_run(conn, account_run_id='run2', environment='SYNTHETIC_TEST')
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    ensure_instrument(conn, account_run_id='run2', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    stage_order(conn, account_run_id='run2', order_id='O1', symbol='EURUSD', side='buy', qty=2.0, bar=1, parent_id=1, action='entry')
    rows = conn.execute("SELECT account_run_id,qty FROM orders WHERE order_id='O1' ORDER BY account_run_id").fetchall()
    assert [(r['account_run_id'], r['qty']) for r in rows] == [('run1', 1.0), ('run2', 2.0)]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO positions(account_run_id,symbol,quantity,updated_at_utc) VALUES ('run1','NOPE',0,'now')")
    close_database(conn)


def test_environment_isolation(tmp_path):
    p, conn = _mkdb(tmp_path, env='SYNTHETIC_TEST')
    close_database(conn)
    with pytest.raises(ValueError):
        initialize_database(p, 'HISTORICAL_REPLAY')
    conn2 = initialize_database(p, 'SYNTHETIC_TEST')
    assert conn2.execute("SELECT value FROM db_metadata WHERE key='environment'").fetchone()[0] == 'SYNTHETIC_TEST'
    close_database(conn2)


def test_sqlite_integrity_check(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    assert integrity_check(conn) == ['ok']
    close_database(conn)


def test_single_writer_contention_separate_processes(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    close_database(conn)
    script = tmp_path / 'lock_worker.py'
    script.write_text(r"""
import sys, time, sqlite3
sys.path.insert(0, sys.argv[3])
from qtrading.paper.database import open_database, acquire_writer_lock, release_writer_lock
p = sys.argv[1]
owner = sys.argv[2]
conn = open_database(p)
try:
    acquire_writer_lock(conn, account_run_id='run1', owner=owner, ttl_seconds=30)
    print('ACQUIRED')
    sys.stdout.flush()
    time.sleep(2)
    release_writer_lock(conn, account_run_id='run1', owner=owner)
    print('RELEASED')
except Exception as e:
    print('ERROR:' + type(e).__name__ + ':' + str(e))
    sys.exit(2)
finally:
    conn.close()
""", encoding='utf-8')
    src = str(ROOT / 'src')
    p1 = subprocess.Popen([sys.executable, str(script), str(p), 'owner1', src], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.5)
    p2 = subprocess.run([sys.executable, str(script), str(p), 'owner2', src], capture_output=True, text=True)
    out1, _ = p1.communicate(timeout=10)
    assert 'ACQUIRED' in out1
    assert p2.returncode != 0
    assert 'ERROR:RuntimeError' in p2.stdout or 'writer lock active' in (p2.stdout + p2.stderr)


def test_writer_lock_recovery_after_unexpected_termination(tmp_path):
    p, conn = _mkdb(tmp_path)
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    close_database(conn)
    script = tmp_path / 'lock_crash.py'
    script.write_text(r"""
import sys, os
sys.path.insert(0, sys.argv[2])
from qtrading.paper.database import open_database, acquire_writer_lock
conn = open_database(sys.argv[1])
acquire_writer_lock(conn, account_run_id='run1', owner='crasher', ttl_seconds=1)
print('LOCKED')
sys.stdout.flush()
os._exit(9)
""", encoding='utf-8')
    src = str(ROOT / 'src')
    r = subprocess.run([sys.executable, str(script), str(p), src], capture_output=True, text=True)
    assert 'LOCKED' in r.stdout
    assert r.returncode == 9
    conn = open_database(p)
    time.sleep(1.2)
    ok = recover_stale_writer_lock(conn, account_run_id='run1', ttl_seconds=1)
    assert ok is True
    acquire_writer_lock(conn, account_run_id='run1', owner='newowner', ttl_seconds=30)
    release_writer_lock(conn, account_run_id='run1', owner='newowner')
    close_database(conn)


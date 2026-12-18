import json
import sqlite3
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.database import (
    initialize_database, open_database, close_database, transaction, register_account_run,
    ensure_instrument, stage_order, record_fill, record_processed_event, get_schema_version,
)
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.order_manager import account_order_id


def _db(tmp_path, name='acct.db'):
    p = tmp_path / name
    conn = initialize_database(p, 'SYNTHETIC_TEST')
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST', initial_equity_usd=100000.0)
    return p, conn


def test_schema_v2_migration(tmp_path):
    p, conn = _db(tmp_path)
    assert get_schema_version(conn) == 3
    cols = {r[1] for r in conn.execute("PRAGMA table_info(fills)").fetchall()}
    assert {'local_order_id','execution_ts_utc','fees_usd','multiplier','quote_to_usd_rate','realized_pnl_usd'}.issubset(cols)
    close_database(conn)


def test_account_wide_order_identity_no_collision(tmp_path):
    p, conn = _db(tmp_path)
    for sym in ['EURUSD','AUDCAD','XAUUSD']:
        ensure_instrument(conn, account_run_id='run1', symbol=sym)
    # same local parent/order ids across instruments must coexist
    for sym in ['EURUSD','AUDCAD','XAUUSD']:
        oid = account_order_id(sym, 'P1-E')
        stage_order(conn, account_run_id='run1', order_id=oid, symbol=sym, side='buy', qty=1.0, bar=10, parent_id=1, action='entry')
    rows = conn.execute("SELECT symbol,order_id FROM orders WHERE account_run_id='run1' ORDER BY symbol").fetchall()
    assert [(r['symbol'], r['order_id']) for r in rows] == [
        ('AUDCAD','AUDCAD|P1-E'), ('EURUSD','EURUSD|P1-E'), ('XAUUSD','XAUUSD|P1-E')
    ]
    # each can be filled independently
    for sym in ['EURUSD','AUDCAD','XAUUSD']:
        oid = account_order_id(sym, 'P1-E')
        res = record_fill(conn, account_run_id='run1', symbol=sym, parent_id=1, order_id=oid, fill_id='F1', bar=10, side='buy', qty=1.0, price=100.0)
        assert res['status'] == 'ok'
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 3
    close_database(conn)


def test_authoritative_fill_comparison_ignores_payload_json(tmp_path):
    p, conn = _db(tmp_path)
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='EURUSD|P1-E', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    r1 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='EURUSD|P1-E', fill_id='F1', bar=1,
                     side='buy', qty=1.0, price=1.1, execution_ts_utc='2020-01-01T00:00:00Z', fees_usd=0.0, multiplier=1.0,
                     payload={'note':'a'})
    assert r1['status'] == 'ok'
    # identical authoritative fields but different payload JSON must be harmless duplicate
    r2 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='EURUSD|P1-E', fill_id='F1', bar=1,
                     side='buy', qty=1.0, price=1.1, execution_ts_utc='2020-01-01T00:00:00Z', fees_usd=0.0, multiplier=1.0,
                     payload={'note':'DIFFERENT'})
    assert r2['status'] == 'duplicate'
    # changed authoritative field with unchanged payload must be rejected
    r3 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='EURUSD|P1-E', fill_id='F1', bar=1,
                     side='buy', qty=1.0, price=1.2, execution_ts_utc='2020-01-01T00:00:00Z', fees_usd=0.0, multiplier=1.0,
                     payload={'note':'a'})
    assert r3['status'] == 'rejected' and r3['reason'] == 'conflicting_fill_identity'
    close_database(conn)


def test_missing_parent_rejected_when_order_has_parent(tmp_path):
    p, conn = _db(tmp_path)
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='EURUSD|P1-E', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    r = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=None, order_id='EURUSD|P1-E', fill_id='F1', bar=1,
                    side='buy', qty=1.0, price=1.1)
    assert r['status'] == 'rejected'
    assert r['reason'] == 'missing_parent_id'
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    close_database(conn)


def test_atomic_outer_transaction_rolls_back(tmp_path):
    p, conn = _db(tmp_path)
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    stage_order(conn, account_run_id='run1', order_id='EURUSD|P1-E', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    try:
        with transaction(conn):
            # insert fill row directly then fail before order/cash updates
            conn.execute("""INSERT INTO fills(account_run_id,symbol,parent_id,order_id,fill_id,bar,side,qty,price,event_identity,payload_json,created_at_utc,local_order_id,execution_ts_utc,fees_usd,multiplier,quote_to_usd_rate,realized_pnl_usd,cash_after_usd,equity_after_usd,fx_source_json)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         ('run1','EURUSD',1,'EURUSD|P1-E','F1',1,'buy',1.0,1.1,'evt','{}','now','P1-E','now',0.0,1.0,1.0,None,None,None,None))
            raise RuntimeError('boom')
    except RuntimeError:
        pass
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM orders WHERE account_run_id='run1' AND order_id='EURUSD|P1-E'").fetchone()['status'] == 'PENDING'
    close_database(conn)


def test_portfolio_account_create_reopen_no_reset(tmp_path):
    p = tmp_path / 'acct2.db'
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    assert acct2.cash_usd == 100000.0
    assert acct2.initial_equity_usd == 100000.0
    acct2.close()


def test_portfolio_apply_fill_long_profit_and_restart(tmp_path):
    p = tmp_path / 'acct3.db'
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    # stage order records in DB for fill validation
    ensure_instrument(acct.conn, account_run_id='run1', symbol='EURUSD')
    stage_order(acct.conn, account_run_id='run1', order_id='EURUSD|P1-E', symbol='EURUSD', side='buy', qty=10.0, bar=1, parent_id=1, action='entry')
    stage_order(acct.conn, account_run_id='run1', order_id='EURUSD|P1-X', symbol='EURUSD', side='sell', qty=10.0, bar=2, parent_id=1, action='exit')
    r1 = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1',
                         bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0, price=1.1000, bid=1.1000, ask=1.1000, multiplier=1.0,
                         quote_to_usd_rate=1.0, fx_source={'mode':'decision'}, event_identity='evt1', is_entry=True, initial_allocated_usd=3571.4285714285716)
    assert r1['status'] == 'ok'
    assert acct.cash_usd == pytest.approx(100000.0)  # no notional deduction
    assert acct.positions['EURUSD'].quantity == pytest.approx(10.0)
    r2 = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X', fill_id='F2',
                         bar=2, execution_ts_utc='2020-01-02T00:00:00Z', side='sell', qty=10.0, price=1.2000, bid=1.2000, ask=1.2000, multiplier=1.0,
                         quote_to_usd_rate=1.0, fx_source={'mode':'decision'}, event_identity='evt2', is_exit=True)
    assert r2['status'] == 'ok'
    # realized = 10 * (1.2-1.1) * 1 * 1 = 1.0 USD
    assert r2['realized_usd_pnl'] == pytest.approx(1.0)
    assert acct.cash_usd == pytest.approx(100001.0)
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    assert acct2.cash_usd == pytest.approx(100001.0)
    assert acct2.positions['EURUSD'].quantity == pytest.approx(0.0)
    acct2.close()


def test_duplicate_fill_after_reopen_no_double_apply(tmp_path):
    p = tmp_path / 'acct4.db'
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    ensure_instrument(acct.conn, account_run_id='run1', symbol='EURUSD')
    stage_order(acct.conn, account_run_id='run1', order_id='EURUSD|P1-E', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    r1 = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1',
                         bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=1.0, price=1.1, bid=1.1, ask=1.1, multiplier=1.0,
                         quote_to_usd_rate=1.0, fx_source={}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    assert r1['status'] == 'ok'
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    r2 = acct2.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1',
                          bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=1.0, price=1.1, bid=1.1, ask=1.1, multiplier=1.0,
                          quote_to_usd_rate=1.0, fx_source={}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    assert r2['status'] == 'duplicate'
    assert acct2.cash_usd == pytest.approx(100000.0)
    assert acct2.positions['EURUSD'].quantity == pytest.approx(1.0)
    acct2.close()

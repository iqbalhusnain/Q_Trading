import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from qtrading.paper.database import (
    initialize_database, open_database, close_database, register_account_run, ensure_instrument,
    stage_order, record_fill, record_incident, record_processed_event, integrity_check,
)
from qtrading.paper.strategy_c import StrategyCInstrument, run_strategy_c_on_series
from scripts.mr_alpha import load_all
import pandas as pd


def _rows(sym='EURUSD', n=2000):
    data=load_all(); d=data[sym]
    rows=[]
    m=min(n,len(d['close']))
    for i in range(m):
        rows.append({'bar_index':i,'date':str(pd.Timestamp(d['dates'].iloc[i]).date()),
                     'open':float(d['open'][i]),'close':float(d['close'][i]),'spread':float(d['spread'][i]),
                     'high':float(d['high'][i]),'low':float(d['low'][i])})
    return rows


def _setup_db(tmp_path, name='f.db'):
    p = tmp_path / name
    conn = initialize_database(p, 'SYNTHETIC_TEST')
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    ensure_instrument(conn, account_run_id='run1', symbol='EURUSD')
    return p, conn


def test_unique_fill_identity_db_constraint(tmp_path):
    p, conn = _setup_db(tmp_path)
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    r1 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    assert r1['status'] == 'ok'
    # same identity same payload => duplicate no-op
    r2 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    assert r2['status'] == 'duplicate'
    n = conn.execute("SELECT COUNT(*) FROM fills WHERE account_run_id='run1'").fetchone()[0]
    assert n == 1
    close_database(conn)


def test_conflicting_duplicate_confirmation_persisted_incident(tmp_path):
    p, conn = _setup_db(tmp_path)
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    # conflicting payload same identity
    r = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.2)
    assert r['status'] == 'rejected'
    assert r['reason'] == 'conflicting_fill_identity'
    n = conn.execute("SELECT COUNT(*) FROM fills WHERE account_run_id='run1'").fetchone()[0]
    assert n == 1
    inc = conn.execute("SELECT category,resolution_status FROM accounting_incidents WHERE account_run_id='run1'").fetchall()
    assert any(i['category'] == 'conflicting_fill_identity' and i['resolution_status']=='rejected' for i in inc)
    close_database(conn)


def test_completed_order_new_fill_id_rejected(tmp_path):
    p, conn = _setup_db(tmp_path)
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    r = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F2', bar=1, side='buy', qty=1.0, price=1.1)
    assert r['status'] == 'rejected'
    assert r['reason'] == 'completed_order_new_fill'
    assert conn.execute("SELECT COUNT(*) FROM fills WHERE account_run_id='run1'").fetchone()[0] == 1
    close_database(conn)


def test_unknown_order_rejected_and_incident(tmp_path):
    p, conn = _setup_db(tmp_path)
    r = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='NOPE', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    assert r['status'] == 'rejected' and r['reason'] == 'unknown_order_id'
    inc = conn.execute("SELECT category, order_id FROM accounting_incidents WHERE account_run_id='run1'").fetchone()
    assert inc['category'] == 'unknown_order_id' and inc['order_id'] == 'NOPE'
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    close_database(conn)


def test_rejected_order_cannot_accept_fill(tmp_path):
    p, conn = _setup_db(tmp_path)
    conn.execute("INSERT INTO orders(account_run_id,order_id,symbol,side,qty,bar,parent_id,action,status,created_at_utc) VALUES ('run1','O1','EURUSD','buy',1.0,1,1,'entry','REJECTED','now')")
    conn.commit()
    r = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    assert r['status'] == 'rejected' and r['reason'] == 'rejected_order_cannot_accept_fill'
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    close_database(conn)


def test_invalid_financial_values_rejected(tmp_path):
    p, conn = _setup_db(tmp_path)
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    with pytest.raises(ValueError):
        record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=0.0)
    with pytest.raises(ValueError):
        record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F2', bar=1, side='buy', qty=float('nan'), price=1.1)
    assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    close_database(conn)


def test_persistent_incident_recording_and_restart(tmp_path):
    p, conn = _setup_db(tmp_path)
    # unknown order creates durable incident
    record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='MISSING', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1)
    close_database(conn)
    conn2 = open_database(p)
    rows = conn2.execute("SELECT category, event_identity, order_id, fill_id, resolution_status, expected_json, received_json, created_at_utc FROM accounting_incidents WHERE account_run_id='run1'").fetchall()
    assert len(rows) == 1
    r = rows[0]
    assert r['category'] == 'unknown_order_id'
    assert r['order_id'] == 'MISSING'
    assert r['fill_id'] == 'F1'
    assert r['resolution_status'] == 'rejected'
    assert r['event_identity'] is not None
    assert r['created_at_utc'] is not None
    close_database(conn2)


def test_duplicate_event_after_restart(tmp_path):
    p, conn = _setup_db(tmp_path)
    stage_order(conn, account_run_id='run1', order_id='O1', symbol='EURUSD', side='buy', qty=1.0, bar=1, parent_id=1, action='entry')
    ev = 'evt:O1:F1:1'
    assert record_processed_event(conn, account_run_id='run1', event_identity=ev, event_type='fill', symbol='EURUSD', payload={'order_id':'O1'}) is True
    r1 = record_fill(conn, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1, event_identity=ev)
    assert r1['status'] == 'ok'
    close_database(conn)

    conn2 = open_database(p)
    # duplicate event identity after restart
    assert record_processed_event(conn2, account_run_id='run1', event_identity=ev, event_type='fill', symbol='EURUSD', payload={'order_id':'O1'}) is False
    # duplicate fill after restart harmless
    r2 = record_fill(conn2, account_run_id='run1', symbol='EURUSD', parent_id=1, order_id='O1', fill_id='F1', bar=1, side='buy', qty=1.0, price=1.1, event_identity=ev)
    assert r2['status'] == 'duplicate'
    assert conn2.execute("SELECT COUNT(*) FROM fills WHERE account_run_id='run1'").fetchone()[0] == 1
    assert integrity_check(conn2) == ['ok']
    close_database(conn2)


def test_interrupted_flip_exact_recovery_persistence(tmp_path):
    rows=_rows('EURUSD', 2000)
    ref=run_strategy_c_on_series('EURUSD', rows)
    ref_parents=pd.DataFrame(ref.parents)
    flipped=ref_parents[ref_parents['flipped']==True].iloc[0]
    flip_exec_bar=int(flipped['flip_execution_bar'])
    parent_id=int(flipped['parent'])

    eng3=StrategyCInstrument('EURUSD')
    for row in rows[:flip_exec_bar]:
        eng3.feed_bar(row)
    assert eng3.st.state == 'PENDING_FLIP'
    row=rows[flip_exec_bar]
    bid, ask = float(row['open']), float(row['open']) + float(row['spread'])
    st=eng3.st
    close_side = 'sell' if eng3.engine.pos.quantity > 0 else 'buy'
    close_order=f"EURUSD|P{parent_id}-X"
    eng3._stage_order(close_order, eng3.symbol, close_side, abs(eng3.engine.pos.quantity), flip_exec_bar, {'action':'flip_close','parent':parent_id})
    close_fills = eng3._simulate_execute(close_order, eng3.symbol, close_side, abs(eng3.engine.pos.quantity), flip_exec_bar, bid, ask)
    post_close_equity=eng3.engine.state().equity
    for f in close_fills:
        eng3._confirm_sim_fill(f, parent_id, st.original_signal_bar, 'flip_close', 'flip_close', flip_exec_bar,
                               flip_decision_bar=st.flip_decision_bar, post_close_equity=post_close_equity,
                               momentum_sizing_price=None, original_sched=st.scheduled_exit_bar)
    snap=json.loads(json.dumps(eng3.get_state()))

    # persist snapshot to sqlite, close, reopen, restore
    p = tmp_path / 'snap.db'
    conn = initialize_database(p, 'SYNTHETIC_TEST')
    register_account_run(conn, account_run_id='run1', environment='SYNTHETIC_TEST')
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS snapshots(account_run_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL)")
        conn.execute("INSERT OR REPLACE INTO snapshots(account_run_id,payload_json) VALUES (?,?)", ('run1', json.dumps(snap)))
    close_database(conn)
    conn2 = open_database(p)
    snap2 = json.loads(conn2.execute("SELECT payload_json FROM snapshots WHERE account_run_id='run1'").fetchone()[0])
    close_database(conn2)

    eng4=StrategyCInstrument('EURUSD')
    eng4.restore_state(snap2)
    for row in rows[flip_exec_bar:]:
        eng4.feed_bar(row)
    eng4.force_close_terminal()

    ref_ids = [(f['order_id'],f['fill_id'],f['leg'],f['bar'],float(f['price']),float(f['qty']),f['side']) for f in ref.fills if f['parent']==parent_id]
    got_ids = [(f['order_id'],f['fill_id'],f['leg'],f['bar'],float(f['price']),float(f['qty']),f['side']) for f in eng4.fills if f['parent']==parent_id]
    assert got_ids == ref_ids
    assert len([f for f in eng4.fills if f['order_id']==f'EURUSD|P{parent_id}-M']) == 1
    assert len([f for f in eng4.fills if f['order_id']==close_order and f['leg']=='flip_close']) == 1

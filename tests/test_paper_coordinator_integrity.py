
import math
import datetime
from pathlib import Path
import os
import sqlite3
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qtrading.paper.portfolio import PortfolioCoordinator
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.strategy_c import StrategyCInstrument


def synthetic_row(i):
    x = (1.0 + 0.001 * math.sin(i * 0.51) + {610: 0.02, 613: 0.03}.get(i, 0.0))
    return {
        "date": str(datetime.date(2020, 1, 1) + datetime.timedelta(days=i)),
        "bar_index": i,
        "open": 1.0 + i * 0.0001,
        "close": x,
        "spread": 0.0002,
        "low": min(x, 1.0),
        "high": max(x, 1.1),
    }


def synthetic_row_ext(i):
    x = (
        1.0
        + 0.001 * math.sin(i * 0.51)
        + {610: 0.02, 613: 0.03, 630: -0.05, 633: -0.07}.get(i, 0.0)
    )
    return {
        "date": str(datetime.date(2020, 1, 1) + datetime.timedelta(days=i)),
        "bar_index": i,
        "open": 1.0 + i * 0.0001,
        "close": x,
        "spread": 0.0002,
        "low": min(x, 1.0),
        "high": max(x, 1.1),
    }


def _open_coord(db_path, *, make_new=False, account_run_id='run1'):
    if not db_path.exists() or make_new:
        if db_path.exists():
            os.remove(db_path)
        for ext in ['-wal', '-shm']:
            try:
                os.remove(str(db_path) + ext)
            except Exception:
                pass
        acct = PortfolioAccount.create(db_path, environment='SYNTHETIC_TEST', account_run_id=account_run_id, initial_equity_usd=100000.0)
        coord = PortfolioCoordinator(acct)
        coord.add_instrument('EURUSD')
        return acct, coord
    acct = PortfolioAccount.open(db_path, account_run_id=account_run_id)
    coord = PortfolioCoordinator(acct)
    coord.add_instrument('EURUSD')
    coord.restore()
    return acct, coord


def _step(coord, row):
    ts = row['date'] + 'T00:00:00Z'
    i = row['bar_index']
    coord.on_open('EURUSD', {'bar': i, 'open': row['open'], 'bid': row['open'], 'ask': row['open'] + row['spread'], 'ts_utc': ts, 'quote_ts_utc': ts})
    coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open'] + row['spread'], 'quote_to_usd_rate': 1.0}})
    coord.on_completed_bar('EURUSD', row)


def _state_summary(acct, coord):
    pos = acct.positions.get('EURUSD')
    st = coord.instruments['EURUSD'].st
    fills = [dict(r) for r in acct.conn.execute("SELECT side,qty,price,bar,parent_id,local_order_id,realized_pnl_usd FROM fills ORDER BY rowid").fetchall()]
    return {
        'cash': acct.cash_usd,
        'pos_qty': pos.quantity if pos else 0.0,
        'fills': fills,
        'state': st.state,
        'st_qty': st.position_qty,
        'parent': st.current_parent_id,
        'scheduled_exit_bar': st.scheduled_exit_bar,
        'original_signal_bar': st.original_signal_bar,
        'original_signal_direction': st.original_signal_direction,
    }


def _install_trigger(conn, name='fail_strategy_persistence'):
    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute(f"""CREATE TRIGGER {name} BEFORE INSERT ON strategy_states BEGIN SELECT RAISE(ABORT,'injected strategy failure'); END;""")
    conn.commit()


def _drop_trigger(conn, name='fail_strategy_persistence'):
    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.commit()


def _install_counted_fail_trigger(conn, fail_on_n: int, name='fail_on_n'):
    conn.execute("DROP TABLE IF EXISTS _fail_counter")
    conn.execute("CREATE TABLE _fail_counter(n INTEGER)")
    conn.execute("INSERT INTO _fail_counter(n) VALUES(0)")
    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute(f"""CREATE TRIGGER {name}
    BEFORE INSERT ON strategy_states
    BEGIN
        UPDATE _fail_counter SET n = n + 1;
        SELECT RAISE(ABORT,'injected strategy failure') WHERE (SELECT n FROM _fail_counter) >= {int(fail_on_n)};
    END;""")
    conn.commit()


def _drop_counted_fail_trigger(conn, name='fail_on_n'):
    conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute("DROP TABLE IF EXISTS _fail_counter")
    conn.commit()


def _run_until(db, rows, upto_bar_inclusive, *, make_new=False):
    acct, coord = _open_coord(db, make_new=make_new)
    for row in rows:
        if row['bar_index'] > upto_bar_inclusive:
            break
        _step(coord, row)
    coord.persist_strategy_states()
    acct.close()


def _resume(db, rows, from_bar, to_bar_inclusive, *, account_run_id='run1'):
    acct, coord = _open_coord(db, make_new=False, account_run_id=account_run_id)
    for row in rows:
        i = row['bar_index']
        if i < from_bar or i > to_bar_inclusive:
            continue
        _step(coord, row)
    coord.persist_strategy_states()
    acct.close()


def _atomic_failure_case(tmp_path, name, rows, setup_upto_bar, fail_bar, expected_after, *, fail_on_n=1, resume_from=None, resume_to=None):
    db = tmp_path / f'{name}.db'
    # uninterrupted reference
    ref_db = tmp_path / f'{name}_ref.db'
    acct, coord = _open_coord(ref_db, make_new=True)
    for row in rows:
        if row['bar_index'] > resume_to:
            break
        _step(coord, row)
    coord.persist_strategy_states()
    ref = _state_summary(acct, coord)
    acct.close()

    # setup
    _run_until(db, rows, setup_upto_bar, make_new=True)

    # inject failure on fail_bar
    acct, coord = _open_coord(db, make_new=False)
    _install_counted_fail_trigger(acct.conn, fail_on_n=fail_on_n)
    row = [r for r in rows if r['bar_index'] == fail_bar][0]
    ts = row['date'] + 'T00:00:00Z'
    i = row['bar_index']
    coord.on_open('EURUSD', {'bar': i, 'open': row['open'], 'bid': row['open'], 'ask': row['open'] + row['spread'], 'ts_utc': ts, 'quote_ts_utc': ts})
    with pytest.raises(Exception):
        coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open'] + row['spread'], 'quote_to_usd_rate': 1.0}})
    # immediate in-memory consistency
    mem = _state_summary(acct, coord)
    acct.close()

    # remove injected trigger (simulates crash recovery to clean DB; failure itself was the injected event)
    acct_tmp = PortfolioAccount.open(db, account_run_id='run1')
    _drop_counted_fail_trigger(acct_tmp.conn)
    acct_tmp.close()

    # reopen fresh
    acct2, coord2 = _open_coord(db, make_new=False)
    dbs = _state_summary(acct2, coord2)
    acct2.close()

    assert mem['cash'] == pytest.approx(dbs['cash'], abs=1e-9)
    assert mem['pos_qty'] == pytest.approx(dbs['pos_qty'], abs=1e-9)
    assert mem['state'] == dbs['state']
    assert mem['st_qty'] == pytest.approx(dbs['st_qty'], abs=1e-9)
    assert mem['fills'] == dbs['fills']

    for k, v in expected_after.items():
        assert dbs[k] == v or (isinstance(v, float) and dbs[k] == pytest.approx(v, abs=1e-9)), (name, k, dbs[k], v)

    # resume safely: re-run fail_bar (idempotent) then continue
    acct3, coord3 = _open_coord(db, make_new=False)
    # re-attempt fail_bar open/pending (no trigger now) then close; then continue
    rowf = [r for r in rows if r['bar_index'] == fail_bar][0]
    tsf = rowf['date'] + 'T00:00:00Z'
    coord3.on_open('EURUSD', {'bar': fail_bar, 'open': rowf['open'], 'bid': rowf['open'], 'ask': rowf['open'] + rowf['spread'], 'ts_utc': tsf, 'quote_ts_utc': tsf})
    coord3.process_pending(ts_utc=tsf, market_marks={'EURUSD': {'bid': rowf['open'], 'ask': rowf['open'] + rowf['spread'], 'quote_to_usd_rate': 1.0}})
    coord3.on_completed_bar('EURUSD', rowf)
    for row in rows:
        i2 = row['bar_index']
        if i2 <= fail_bar or i2 > resume_to:
            continue
        _step(coord3, row)
    coord3.persist_strategy_states()
    after = _state_summary(acct3, coord3)
    acct3.close()

    assert len(after['fills']) == len(ref['fills'])
    for a,b in zip(after['fills'], ref['fills']):
        assert a['side'] == b['side']
        assert a['bar'] == b['bar']
        assert a['qty'] == pytest.approx(b['qty'], abs=1e-9)
        assert a['price'] == pytest.approx(b['price'], abs=1e-9)
        assert a['parent_id'] == b['parent_id']
        assert a['local_order_id'] == b['local_order_id']
    assert after['cash'] == pytest.approx(ref['cash'], abs=1e-9)
    assert after['pos_qty'] == pytest.approx(ref['pos_qty'], abs=1e-9)
    assert after['state'] == ref['state']
    assert after['st_qty'] == pytest.approx(ref['st_qty'], abs=1e-9)
    return {'mem': mem, 'db': dbs, 'after': after, 'ref': ref}


def test_atomic_failure_A_fresh_entry(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    res = _atomic_failure_case(tmp_path, 'A', rows, setup_upto_bar=610, fail_bar=611,
        expected_after={'state': 'PENDING_ENTRY', 'pos_qty': 0.0, 'st_qty': 0.0},
        fail_on_n=1, resume_from=611, resume_to=632)
    assert len(res['db']['fills']) == 0
    assert len(res['after']['fills']) == 4


def test_atomic_failure_B_reversal_closure(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    # setup through 613 (entry filled at 611, flip scheduled -> PENDING_FLIP)
    res = _atomic_failure_case(tmp_path, 'B', rows, setup_upto_bar=613, fail_bar=614,
        expected_after={'state': 'PENDING_FLIP', 'st_qty': pytest.approx(-3365.779447204384, abs=1e-6)},
        fail_on_n=1, resume_from=614, resume_to=632)
    # after failure only 1 fill (the entry) should exist; flip_close was not committed
    assert len(res['db']['fills']) == 1
    assert len(res['after']['fills']) == 4
    assert res['after']['pos_qty'] == pytest.approx(0.0, abs=1e-9)


def test_atomic_failure_C_momentum_open(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    # fail on second strategy_states insert during bar 614 (flip_open after flip_close)
    res = _atomic_failure_case(tmp_path, 'C', rows, setup_upto_bar=613, fail_bar=614,
        expected_after={'state': 'PENDING_FLIP', 'st_qty': 0.0, 'pos_qty': 0.0},
        fail_on_n=2, resume_from=614, resume_to=632)
    # flip_close committed, flip_open failed atomically (interruption between flip legs)
    assert len(res['db']['fills']) == 2
    # after resume, the flip_open should be applied (and flip_close should not duplicate)
    assert len(res['after']['fills']) == 4
    assert res['after']['pos_qty'] == pytest.approx(0.0, abs=1e-9)


def test_atomic_failure_D_scheduled_liquidation(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    res = _atomic_failure_case(tmp_path, 'D', rows, setup_upto_bar=630, fail_bar=631,
        expected_after={'state': 'MOMENTUM'},
        fail_on_n=1, resume_from=631, resume_to=632)
    assert len(res['db']['fills']) == 3
    assert len(res['after']['fills']) == 4
    assert res['after']['pos_qty'] == pytest.approx(0.0, abs=1e-9)


def test_atomic_failure_E_shared_open_exit_and_reentry(tmp_path):
    rows = [synthetic_row_ext(i) for i in range(653)]
    # bar 631 is shared-open: exit of parent 1 and entry of parent 2
    # fail on the second strategy_states insert (entry) so exit committed but entry not
    res = _atomic_failure_case(tmp_path, 'E', rows, setup_upto_bar=630, fail_bar=631,
        expected_after={'state': 'FLAT', 'st_qty': 0.0, 'pos_qty': 0.0},
        fail_on_n=2, resume_from=631, resume_to=652)
    # exit committed, entry failed atomically
    assert len(res['db']['fills']) == 4  # entry, flip_close, flip_open, exit
    assert len(res['after']['fills']) == 8


def test_defect2_extended_two_parent_eight_fills(tmp_path):
    rows = [synthetic_row_ext(i) for i in range(653)]
    # standalone reference
    standalone = StrategyCInstrument('EURUSD')
    for row in rows:
        if row['bar_index'] > 652:
            break
        standalone.feed_bar(row)
    # find fills up to 652
    standalone_fills = [f for f in standalone.fills if f['bar'] <= 652]
    assert len(standalone_fills) == 8

    db = tmp_path / 'ext.db'
    acct, coord = _open_coord(db, make_new=True)
    for row in rows:
        if row['bar_index'] > 652:
            break
        _step(coord, row)
    coord.persist_strategy_states()

    fills = [dict(r) for r in acct.conn.execute("SELECT side,qty,price,bar,parent_id,local_order_id,realized_pnl_usd FROM fills ORDER BY rowid").fetchall()]
    assert len(fills) == 8
    # first 5 same as before
    assert fills[0]['bar'] == 611 and fills[0]['side'] == 'sell'
    assert fills[1]['bar'] == 614 and fills[1]['side'] == 'buy'
    assert fills[2]['bar'] == 614 and fills[2]['side'] == 'buy'
    assert fills[3]['bar'] == 631 and fills[3]['side'] == 'sell'
    assert fills[4]['bar'] == 631 and fills[4]['side'] == 'buy'  # second parent entry (long)
    assert fills[5]['bar'] == 634 and fills[5]['side'] == 'sell' # flip close
    assert fills[6]['bar'] == 634 and fills[6]['side'] == 'sell' # momentum open (short)
    assert fills[7]['bar'] == 651 and fills[7]['side'] == 'buy'  # final liquidation

    # parent ids
    assert fills[0]['parent_id'] == 1
    assert fills[3]['parent_id'] == 1
    assert fills[4]['parent_id'] == 2
    assert fills[7]['parent_id'] == 2

    # signal metadata after second entry
    st = coord.instruments['EURUSD'].st
    # after full run it's flat (exited at 651)
    assert st.state == 'FLAT'
    # check metadata was set correctly at bar 631 by replaying to that point
    acct.close()

    db2 = tmp_path / 'ext2.db'
    acct2, coord2 = _open_coord(db2, make_new=True)
    for row in rows:
        if row['bar_index'] > 631:
            break
        _step(coord2, row)
    st2 = coord2.instruments['EURUSD'].st
    assert st2.current_parent_id == 2
    assert st2.original_signal_bar == 630
    assert st2.original_signal_direction == -1
    assert st2.scheduled_exit_bar == 651  # 631 + 20
    assert st2.position_qty > 0  # long
    acct2.close()

    # independent reconciliation (straightforward arithmetic)
    acct3 = PortfolioAccount.open(db, account_run_id='run1')
    fills3 = [dict(r) for r in acct3.conn.execute("SELECT side,qty,price,realized_pnl_usd FROM fills ORDER BY rowid").fetchall()]
    # Parent 1 (short entry at bar 611: bid=1.0611, ask=1.0613)
    q1 = 100000.0/28.0/1.0611  # sell at bid
    pnl1_close = q1 * (1.0611 - 1.0616)  # buy to close at ask 1.0616
    sleeve1 = 100000.0/28.0 + pnl1_close
    q1m = sleeve1 / 1.0616  # buy momentum at ask 1.0616
    pnl1_exit = q1m * (1.0631 - 1.0616)  # sell at bid 1.0631
    equity_after_p1 = 100000.0 + pnl1_close + pnl1_exit
    # Parent 2 (long entry at bar 631: bid=1.0631, ask=1.0633)
    q2 = equity_after_p1/28.0/1.0633
    pnl2_close = q2 * (1.0634 - 1.0633)  # sell to close at bid 1.0634
    sleeve2 = equity_after_p1/28.0 + pnl2_close
    q2m = sleeve2 / 1.0634  # sell momentum at bid 1.0634
    pnl2_exit = q2m * (1.0634 - 1.0653)  # buy to close at ask 1.0653
    expected_final = 100000.0 + pnl1_close + pnl1_exit + pnl2_close + pnl2_exit
    # reconcile fills
    assert fills3[0]['price'] == pytest.approx(1.0611)
    assert abs(fills3[0]['qty']) == pytest.approx(q1, abs=1e-6)
    assert fills3[3]['price'] == pytest.approx(1.0631)
    assert fills3[4]['price'] == pytest.approx(1.0633)
    assert abs(fills3[4]['qty']) == pytest.approx(q2, abs=1e-6)
    assert fills3[7]['price'] == pytest.approx(1.0653)
    assert fills3[7]['realized_pnl_usd'] == pytest.approx(pnl2_exit, abs=1e-6)
    assert acct3.cash_usd == pytest.approx(expected_final, abs=1e-6)
    assert len(fills3) == 8
    acct3.close()


def test_defect2_restart_after_shared_open_handover_and_second_momentum(tmp_path):
    rows = [synthetic_row_ext(i) for i in range(653)]
    ref_db = tmp_path / 'ref.db'
    acct, coord = _open_coord(ref_db, make_new=True)
    for row in rows:
        if row['bar_index'] > 652:
            break
        _step(coord, row)
    coord.persist_strategy_states()
    ref = _state_summary(acct, coord)
    acct.close()

    # restart after shared-open handover (after bar 631)
    db1 = tmp_path / 'r631.db'
    _run_until(db1, rows, 631, make_new=True)
    _resume(db1, rows, 632, 652)
    acct1, coord1 = _open_coord(db1, make_new=False)
    s1 = _state_summary(acct1, coord1); acct1.close()
    assert len(s1['fills']) == 8
    assert s1['cash'] == pytest.approx(ref['cash'], abs=1e-9)
    assert s1['pos_qty'] == pytest.approx(ref['pos_qty'], abs=1e-9)

    # restart during second momentum leg (after bar 634)
    db2 = tmp_path / 'r634.db'
    _run_until(db2, rows, 634, make_new=True)
    _resume(db2, rows, 635, 652)
    acct2, coord2 = _open_coord(db2, make_new=False)
    s2 = _state_summary(acct2, coord2); acct2.close()
    assert len(s2['fills']) == 8
    assert s2['cash'] == pytest.approx(ref['cash'], abs=1e-9)
    assert s2['pos_qty'] == pytest.approx(ref['pos_qty'], abs=1e-9)


def test_defect3_missing_bid_ask_not_fabricated(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    db = tmp_path / 'q.db'
    acct, coord = _open_coord(db, make_new=True)
    # run to bar 610 close
    for row in rows[:611]:
        _step(coord, row)
    # now pending entry exists for 611
    row = rows[611]
    ts = row['date'] + 'T00:00:00Z'
    # missing bid/ask
    out = coord.on_open('EURUSD', {'bar': 611, 'open': row['open'], 'ts_utc': ts, 'quote_ts_utc': ts})
    res = coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open']+row['spread'], 'quote_to_usd_rate': 1.0}})
    assert len(res) == 0
    pos = acct.positions.get('EURUSD')
    assert pos is None or pos.quantity == 0.0
    assert acct.cash_usd == pytest.approx(100000.0)
    fills = list(acct.conn.execute('SELECT * FROM fills').fetchall())
    assert len(fills) == 0
    incidents = list(acct.conn.execute("SELECT * FROM accounting_incidents WHERE category='missing_bid_ask'").fetchall())
    assert len(incidents) >= 1

    # subsequent valid quote delivery should execute
    out2 = coord.on_open('EURUSD', {'bar': 611, 'open': row['open'], 'bid': row['open'], 'ask': row['open']+row['spread'], 'ts_utc': ts, 'quote_ts_utc': ts})
    res2 = coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open']+row['spread'], 'quote_to_usd_rate': 1.0}})
    assert any(r.get('status') == 'ok' for r in res2)
    # duplicate delivery (same bar/event) should not duplicate fill
    out3 = coord.on_open('EURUSD', {'bar': 611, 'open': row['open'], 'bid': row['open'], 'ask': row['open']+row['spread'], 'ts_utc': ts, 'quote_ts_utc': ts})
    res3 = coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open']+row['spread'], 'quote_to_usd_rate': 1.0}})
    fills2 = list(acct.conn.execute('SELECT * FROM fills').fetchall())
    assert len(fills2) == 1
    acct.close()


def test_defect3_invalid_quotes_rejected(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    db = tmp_path / 'q2.db'
    acct, coord = _open_coord(db, make_new=True)
    for row in rows[:611]:
        _step(coord, row)
    row = rows[611]
    ts = row['date'] + 'T00:00:00Z'
    base = {'bar': 611, 'open': row['open'], 'ts_utc': ts, 'quote_ts_utc': ts}

    bads = [
        {'bid': None, 'ask': 1.0},
        {'bid': 1.0, 'ask': None},
        {'bid': float('nan'), 'ask': 1.0},
        {'bid': 1.0, 'ask': float('inf')},
        {'bid': 0.0, 'ask': 1.0},
        {'bid': -1.0, 'ask': 1.0},
        {'bid': 1.0, 'ask': 0.0},
        {'bid': 1.1, 'ask': 1.0},  # crossed
    ]
    for extra in bads:
        out = coord.on_open('EURUSD', {**base, **extra})
        coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open']+row['spread'], 'quote_to_usd_rate': 1.0}})
        assert acct.cash_usd == pytest.approx(100000.0)
        pos = acct.positions.get('EURUSD')
        assert pos is None or pos.quantity == 0.0

    # future quote timestamp relative to the execution event timestamp
    out = coord.on_open('EURUSD', {'bar': 611, 'open': row['open'], 'bid': row['open'], 'ask': row['open']+row['spread'],
                                   'ts_utc': ts, 'quote_ts_utc': '2099-01-01T00:00:00Z'})
    coord.process_pending(ts_utc=ts, market_marks={'EURUSD': {'bid': row['open'], 'ask': row['open']+row['spread'], 'quote_to_usd_rate': 1.0}})
    assert acct.cash_usd == pytest.approx(100000.0)
    pos = acct.positions.get('EURUSD')
    assert pos is None or pos.quantity == 0.0

    fills = list(acct.conn.execute('SELECT * FROM fills').fetchall())
    assert len(fills) == 0
    incidents = list(acct.conn.execute("SELECT category FROM accounting_incidents").fetchall())
    cats = {r['category'] for r in incidents}
    assert 'missing_bid_ask' in cats
    assert 'nonfinite_quote' in cats or 'nonpositive_quote' in cats or 'crossed_quote' in cats
    assert 'future_quote_timestamp' in cats
    acct.close()

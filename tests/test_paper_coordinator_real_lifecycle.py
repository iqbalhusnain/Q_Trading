import math
import datetime
import os
import sys
import pytest

ROOT = Path = __import__('pathlib').Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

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


def _open_coord(db_path, *, make_new=False):
    if not db_path.exists() or make_new:
        if db_path.exists():
            os.remove(db_path)
        for ext in ['-wal','-shm']:
            try:
                os.remove(str(db_path) + ext)
            except Exception:
                pass
        acct = PortfolioAccount.create(db_path, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
        coord = PortfolioCoordinator(acct)
        coord.add_instrument('EURUSD')
        return acct, coord
    acct = PortfolioAccount.open(db_path, account_run_id='run1')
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


def _run_coordinator(rows, *, db_path, make_new=False):
    acct, coord = _open_coord(db_path, make_new=make_new)
    for row in rows:
        _step(coord, row)
    coord.persist_strategy_states()
    acct.close()
    return db_path


def _assert_qty_invariant(acct, coord, symbol='EURUSD'):
    st = coord.instruments[symbol].st
    pos = acct.positions.get(symbol)
    acct_qty = pos.quantity if pos is not None else 0.0
    assert st.position_qty == pytest.approx(acct_qty, abs=1e-9)


def test_genuine_strategy_c_lifecycle_four_fills(tmp_path):
    # standalone reference
    standalone = StrategyCInstrument('EURUSD')
    for i in range(633):
        standalone.feed_bar(synthetic_row(i))
    assert len(standalone.fills) == 4

    db = tmp_path / 'life.db'
    # run with invariant checks after every bar
    acct_live = PortfolioAccount.create(db, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    coord_live = PortfolioCoordinator(acct_live)
    coord_live.add_instrument('EURUSD')
    for i in range(633):
        row = synthetic_row(i)
        _step(coord_live, row)
        _assert_qty_invariant(acct_live, coord_live)
    coord_live.persist_strategy_states()
    acct_live.close()

    acct = PortfolioAccount.open(db, account_run_id='run1')
    fills = list(acct.conn.execute("SELECT * FROM fills ORDER BY rowid").fetchall())
    assert len(fills) == 4
    # expected values (independent arithmetic)
    start = 100000.0
    sleeve = start / 28.0
    entry_price = 1.0611
    short_qty_mag = sleeve / entry_price
    assert short_qty_mag == pytest.approx(3365.779447204384)
    reversal_close = 1.0616
    reversal_pnl = short_qty_mag * (entry_price - reversal_close)
    assert reversal_pnl == pytest.approx(-1.682889723603, abs=1e-6)
    post_close_sleeve = sleeve + reversal_pnl
    momentum_qty = post_close_sleeve / reversal_close
    assert momentum_qty == pytest.approx(3362.608969202118, abs=1e-6)
    exit_price = 1.0631
    momentum_pnl = momentum_qty * (exit_price - reversal_close)
    final_equity = start + reversal_pnl + momentum_pnl
    assert final_equity == pytest.approx(100003.3610237302, abs=1e-6)

    # actual
    assert fills[0]['side'] == 'sell'
    assert fills[0]['bar'] == 611
    assert fills[0]['price'] == pytest.approx(1.0611)
    assert abs(fills[0]['qty']) == pytest.approx(short_qty_mag)
    assert fills[0]['qty'] < 0

    assert fills[1]['side'] == 'buy'
    assert fills[1]['bar'] == 614
    assert fills[1]['price'] == pytest.approx(1.0616)
    assert abs(fills[1]['qty']) == pytest.approx(short_qty_mag)

    assert fills[2]['side'] == 'buy'
    assert fills[2]['bar'] == 614
    assert fills[2]['price'] == pytest.approx(1.0616)
    assert abs(fills[2]['qty']) == pytest.approx(momentum_qty, abs=1e-6)

    assert fills[3]['side'] == 'sell'
    assert fills[3]['bar'] == 631
    assert fills[3]['price'] == pytest.approx(1.0631)
    assert abs(fills[3]['qty']) == pytest.approx(momentum_qty, abs=1e-6)

    assert acct.cash_usd == pytest.approx(final_equity, abs=1e-6)
    pos = acct.positions.get('EURUSD')
    assert pos is None or abs(pos.quantity) == 0.0
    acct.close()

    # strategy state
    acct2 = PortfolioAccount.open(db, account_run_id='run1')
    coord = PortfolioCoordinator(acct2)
    coord.add_instrument('EURUSD')
    coord.restore()
    st = coord.instruments['EURUSD'].st
    assert st.state == 'FLAT'
    assert st.position_qty == 0.0
    assert st.current_parent_id is None
    assert st.scheduled_exit_bar is None
    acct2.close()


def test_genuine_lifecycle_restart_checkpoints(tmp_path):
    rows = [synthetic_row(i) for i in range(633)]
    # uninterrupted reference
    db_ref = tmp_path / 'ref.db'
    _run_coordinator(rows, db_path=db_ref, make_new=True)
    acct_ref = PortfolioAccount.open(db_ref, account_run_id='run1')
    ref_fills = [dict(r) for r in acct_ref.conn.execute("SELECT symbol,side,qty,price,realized_pnl_usd,bar,parent_id,local_order_id FROM fills ORDER BY rowid").fetchall()]
    ref_cash = acct_ref.cash_usd
    ref_state = acct_ref.conn.execute("SELECT state_json FROM strategy_states WHERE account_run_id=? AND symbol=?", ('run1','EURUSD')).fetchone()['state_json']
    ref_acct_state = {
        'cash_usd': acct_ref.cash_usd,
        'pos_qty': (acct_ref.positions.get('EURUSD').quantity if acct_ref.positions.get('EURUSD') else 0.0),
        'realized': (acct_ref.positions.get('EURUSD').realized_pnl_usd if acct_ref.positions.get('EURUSD') else 0.0),
    }
    acct_ref.close()

    checkpoints = [610, 611, 613, 614, 630, 631, 632]
    for cp in checkpoints:
        db = tmp_path / f'cp_{cp}.db'
        acct, coord = _open_coord(db, make_new=True)
        # run up to checkpoint inclusive
        for row in rows[:cp+1]:
            _step(coord, row)
        coord.persist_strategy_states()
        # invariant at checkpoint
        _assert_qty_invariant(acct, coord)
        # capture checkpoint state
        cp_fills = len(acct.conn.execute('SELECT 1 FROM fills').fetchall())
        acct.close()

        # restart fresh objects
        acct2, coord2 = _open_coord(db, make_new=False)
        _assert_qty_invariant(acct2, coord2)
        # continue remaining
        for row in rows[cp+1:]:
            _step(coord2, row)
        coord2.persist_strategy_states()
        _assert_qty_invariant(acct2, coord2)

        fills = [dict(r) for r in acct2.conn.execute("SELECT symbol,side,qty,price,realized_pnl_usd,bar,parent_id,local_order_id FROM fills ORDER BY rowid").fetchall()]
        cash = acct2.cash_usd
        state_json = acct2.conn.execute("SELECT state_json FROM strategy_states WHERE account_run_id=? AND symbol=?", ('run1','EURUSD')).fetchone()['state_json']
        pos = acct2.positions.get('EURUSD')
        pos_qty = pos.quantity if pos else 0.0
        acct2.close()

        assert len(fills) == len(ref_fills) == 4, (cp, len(fills), cp_fills)
        for a,b in zip(fills, ref_fills):
            assert a['side'] == b['side']
            assert a['bar'] == b['bar']
            assert a['qty'] == pytest.approx(b['qty'], abs=1e-9)
            assert a['price'] == pytest.approx(b['price'], abs=1e-9)
            assert a['realized_pnl_usd'] == pytest.approx(b['realized_pnl_usd'], abs=1e-9)
            assert a['parent_id'] == b['parent_id']
            assert a['local_order_id'] == b['local_order_id']
        assert cash == pytest.approx(ref_cash, abs=1e-9)
        assert pos_qty == pytest.approx(ref_acct_state['pos_qty'], abs=1e-9)
        assert state_json == ref_state

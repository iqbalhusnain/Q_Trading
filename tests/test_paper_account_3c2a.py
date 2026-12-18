import json
import sqlite3
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.account import PortfolioAccount
from qtrading.paper.database import initialize_database, close_database, register_account_run, ensure_instrument, stage_order, record_fill, transaction
from qtrading.paper.valuation import mark_position_usd, liquidation_mark


def mk(tmp_path, name='t.db'):
    p = tmp_path / name
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    return p, acct


def stage(acct, order_id, symbol, side, qty, bar, parent_id, action):
    ensure_instrument(acct.conn, account_run_id=acct.account_run_id, symbol=symbol)
    stage_order(acct.conn, account_run_id=acct.account_run_id, order_id=order_id, symbol=symbol, side=side, qty=qty, bar=bar, parent_id=parent_id, action=action)


def test_defect1_post_fill_equity_includes_unrealized_spread(tmp_path):
    p, acct = mk(tmp_path)
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10000.0, 1, 1, 'entry')
    # Mandatory fixture: long 10000 EURUSD, entry ask 1.1002, current bid 1.1000
    r = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10000.0,
                        price=1.1002, bid=1.1000, ask=1.1002, multiplier=1.0, quote_to_usd_rate=1.0,
                        fx_source={'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','mode':'decision'},
                        event_identity='evt1', is_entry=True, initial_allocated_usd=100000.0/28)
    assert r['status'] == 'ok'
    assert r['cash_after_usd'] == pytest.approx(100000.0)
    assert r['unrealized_usd_after'] == pytest.approx(-2.0)
    assert r['equity_after_usd'] == pytest.approx(99998.0)
    assert r['equity_status'] == 'complete'

    # Open second instrument while first has nonzero unrealized P&L; equity must include both.
    stage(acct, 'AUDCAD|P1-E', 'AUDCAD', 'sell', 1000.0, 1, 1, 'entry')
    r2 = acct.apply_fill(symbol='AUDCAD', parent_id=1, local_parent_id=1, order_id='AUDCAD|P1-E', local_order_id='P1-E',
                         fill_id='F2', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=1000.0,
                         price=0.9000, bid=0.9000, ask=0.9005, multiplier=1.0, quote_to_usd_rate=0.75,
                         fx_source={'source_symbol':'USDCAD','source_date':'2019-12-31','source_price':1.3333333333333333,'direction':'inverse','mode':'decision'},
                         event_identity='evt2', is_entry=True, initial_allocated_usd=100000.0/28,
                         valuation_marks={'EURUSD': {'bid':1.1000,'ask':1.1002,'quote_to_usd_rate':1.0}})
    # EURUSD unrealized still -2. AUDCAD short entered at bid 0.9000, liquidation mark is ask 0.9005 => unrealized = -1000*(0.9005-0.9000)*1*0.75 = -0.375
    assert r2['status'] == 'ok'
    assert r2['unrealized_usd_after'] == pytest.approx(-2.0 + (-0.375))
    assert r2['equity_after_usd'] == pytest.approx(100000.0 - 2.0 - 0.375)
    acct.close()


def test_defect2_position_marks_persist_real_bid_ask(tmp_path):
    p, acct = mk(tmp_path)
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 1000.0, 1, 1, 'entry')
    acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                    fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=1000.0,
                    price=110.20, bid=110.10, ask=110.20, multiplier=1.0, quote_to_usd_rate=1/110.0,
                    fx_source={'source_symbol':'USDJPY','source_date':'2019-12-31','source_price':110.0,'direction':'inverse','mode':'decision'},
                    event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    # mark at EOD
    marks = {
        'USDJPY': {'bid':110.50,'ask':110.60},
        '_market': {
            'USDJPY': {'2020-01-01': {'close': 110.55, 'bid':110.50,'ask':110.60}, '_dates':['2019-12-31','2020-01-01'], '2019-12-31':{'close':110.0,'bid':109.9,'ask':110.1}}
        },
        '_dates_by_symbol': {'USDJPY':['2019-12-31','2020-01-01']},
    }
    # provide market for FX lookup in mark mode
    marks['_market']['USDJPY'] = {'2020-01-01': {'close': 110.55, 'bid':110.50,'ask':110.60}, '2019-12-31':{'close':110.0,'bid':109.9,'ask':110.1}}
    res = acct.record_daily_valuation(date='2020-01-01', marks=marks, ts_utc='2020-01-01T23:59:59Z', valuation_purpose='daily_mark')
    rows = acct.conn.execute("SELECT * FROM position_marks WHERE account_run_id='run1'").fetchall()
    assert len(rows) == 1
    r = dict(rows[0])
    assert r['symbol'] == 'USDJPY'
    # actual instrument bid/ask stored (not FX source)
    assert r['symbol_bid'] == pytest.approx(110.50)
    assert r['symbol_ask'] == pytest.approx(110.60)
    assert r['bid'] == pytest.approx(110.50)
    assert r['ask'] == pytest.approx(110.60)
    assert r['liquidation_mark'] == pytest.approx(110.50)  # long -> bid
    assert r['position_quantity'] == pytest.approx(1000.0)
    assert r['avg_entry_price'] == pytest.approx(110.20)
    assert r['multiplier'] == pytest.approx(1.0)
    assert r['quote_to_usd_rate'] == pytest.approx(1/110.55)
    assert r['fx_source_symbol'] == 'USDJPY'
    assert r['fx_source_price'] == pytest.approx(110.55)
    assert r['valuation_purpose'] == 'daily_mark'
    # recompute
    expected = mark_position_usd(signed_qty=1000.0, avg_entry_price=110.20, mark_price=110.50, multiplier=1.0, quote_to_usd_rate=1/110.55)
    assert r['unrealized_pnl_usd'] == pytest.approx(expected, abs=1e-6)
    assert res['unrealized_usd'] == pytest.approx(expected, abs=1e-6)

    # repeated processing should not duplicate
    acct.record_daily_valuation(date='2020-01-01', marks=marks, ts_utc='2020-01-01T23:59:59Z', valuation_purpose='daily_mark')
    rows2 = acct.conn.execute("SELECT * FROM position_marks WHERE account_run_id='run1' AND valuation_purpose='daily_mark'").fetchall()
    assert len(rows2) == 1
    acct.close()


def test_defect3_parent_trade_preserves_original_entry(tmp_path):
    p, acct = mk(tmp_path)
    # entry
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                    fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0,
                    price=1.1000, bid=1.0999, ask=1.1000, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    # exit
    stage(acct, 'EURUSD|P1-X', 'EURUSD', 'sell', 10.0, 5, 1, 'exit')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X',
                    fill_id='F2', bar=5, execution_ts_utc='2020-01-05T00:00:00Z', side='sell', qty=10.0,
                    price=1.1050, bid=1.1050, ask=1.1051, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='evt2', is_exit=True)
    row = acct.conn.execute("SELECT * FROM parent_trades WHERE account_run_id='run1' AND symbol='EURUSD' AND parent_id=1").fetchone()
    assert row is not None
    assert row['entry_bar'] == 1
    assert row['original_entry_bar'] == 1
    assert row['opened_at_utc'] == '2020-01-01T00:00:00Z'
    assert row['original_entry_ts_utc'] == '2020-01-01T00:00:00Z'
    assert row['original_direction'] == 'long'
    assert row['side'] == 'long'  # preserved original direction
    assert row['state'] == 'CLOSED'
    assert row['final_exit_bar'] == 5
    assert row['final_exit_ts_utc'] == '2020-01-05T00:00:00Z'
    payload = json.loads(row['payload_json'])
    assert payload['original_allocated_usd'] == pytest.approx(1000.0)
    assert payload['original_direction'] == 'long'
    acct.close()


def test_defect4_fx_conflict_rejected_and_state_unchanged(tmp_path):
    p, acct = mk(tmp_path)
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    fx1 = {'source_symbol':'USDJPY','source_date':'2019-12-31','source_price':110.0,'direction':'inverse','mode':'decision'}
    r1 = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                         fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                         price=110.0, bid=109.9, ask=110.0, multiplier=1.0, quote_to_usd_rate=1/110.0,
                         fx_source=fx1, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    assert r1['status'] == 'ok'
    cash_before = acct.cash_usd
    pos_before = acct.positions['USDJPY'].quantity

    # same fill identity but changed FX rate/source must be rejected
    fx2 = {'source_symbol':'USDJPY','source_date':'2019-12-31','source_price':100.0,'direction':'inverse','mode':'decision'}  # wrong
    r2 = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                         fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                         price=110.0, bid=109.9, ask=110.0, multiplier=1.0, quote_to_usd_rate=1/100.0,
                         fx_source=fx2, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    assert r2['status'] in ('duplicate','rejected')
    # if authoritative FX differs, must be rejected
    if r2['status'] == 'rejected':
        assert r2['fill']['reason'] == 'conflicting_fill_identity'
    # state unchanged
    assert acct.cash_usd == pytest.approx(cash_before)
    assert acct.positions['USDJPY'].quantity == pytest.approx(pos_before)
    # DB unchanged
    fills = acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    assert fills == 1
    acct.close()


def test_defect5_rollback_keeps_object_consistent_without_manual_reload(tmp_path):
    p, acct = mk(tmp_path)
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10.0, 1, 1, 'entry')
    cash0 = acct.cash_usd
    pos0 = acct.positions.get('EURUSD')

    # force failure after in-memory mutation by breaking DB mid-transaction via trigger
    acct.conn.execute("CREATE TABLE boom(x TEXT)")
    acct.conn.execute("""CREATE TRIGGER boom_trig AFTER INSERT ON cash_ledger BEGIN
        INSERT INTO boom(x) VALUES ((SELECT CASE WHEN NEW.symbol='EURUSD' THEN RAISE(ABORT,'boom') ELSE 'ok' END));
    END;""")
    with pytest.raises(Exception):
        acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0,
                        price=1.1000, bid=1.0999, ask=1.1000, multiplier=1.0, quote_to_usd_rate=1.0,
                        fx_source={}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)

    # no manual reload; object must already be consistent
    assert acct.cash_usd == pytest.approx(cash0)
    assert ('EURUSD' not in acct.positions) or (acct.positions['EURUSD'].quantity == pytest.approx(0.0))
    # DB consistent
    row = acct.conn.execute("SELECT value_json FROM account_config WHERE account_run_id='run1' AND key='account_state'").fetchone()
    st = json.loads(row['value_json'])
    assert st['cash_usd'] == pytest.approx(cash0)
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    assert acct.conn.execute("SELECT status FROM orders WHERE order_id='EURUSD|P1-E'").fetchone()['status'] == 'PENDING'
    acct.close()


def test_defect1_short_direction_equity(tmp_path):
    p, acct = mk(tmp_path, 't2.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'sell', 10000.0, 1, 1, 'entry')
    # short entered at bid 1.1000, current ask 1.1002 => unrealized = -10000*(1.1002-1.1000)*1*1 = -2
    r = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=10000.0,
                        price=1.1000, bid=1.1000, ask=1.1002, multiplier=1.0, quote_to_usd_rate=1.0,
                        fx_source={}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'ok'
    assert r['cash_after_usd'] == pytest.approx(100000.0)
    assert r['unrealized_usd_after'] == pytest.approx(-2.0)
    assert r['equity_after_usd'] == pytest.approx(99998.0)
    acct.close()


def test_defect2_marks_eurusd_short_usdjpy_short_xauusd_eurchf_multi_no_fill(tmp_path):
    p, acct = mk(tmp_path, 't3.db')
    # EURUSD short
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'sell', 10000.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                    fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=10000.0,
                    price=1.1000, bid=1.1000, ask=1.1002, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity'}, event_identity='e1', is_entry=True, initial_allocated_usd=1000.0)
    # USDJPY short
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'sell', 1000.0, 1, 1, 'entry')
    acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                    fill_id='F2', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=1000.0,
                    price=110.00, bid=110.00, ask=110.10, multiplier=1.0, quote_to_usd_rate=1/110.0,
                    fx_source={'source_symbol':'USDJPY','source_date':'2019-12-31','source_price':110.0,'direction':'inverse'}, event_identity='e2', is_entry=True, initial_allocated_usd=1000.0,
                    valuation_marks={'EURUSD': {'bid':1.1000,'ask':1.1002,'quote_to_usd_rate':1.0}})
    # XAUUSD long with multiplier 100
    stage(acct, 'XAUUSD|P1-E', 'XAUUSD', 'buy', 2.0, 1, 1, 'entry')
    acct.apply_fill(symbol='XAUUSD', parent_id=1, local_parent_id=1, order_id='XAUUSD|P1-E', local_order_id='P1-E',
                    fill_id='F3', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=2.0,
                    price=1500.0, bid=1499.5, ask=1500.0, multiplier=100.0, quote_to_usd_rate=1.0,
                    fx_source={'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity'}, event_identity='e3', is_entry=True, initial_allocated_usd=1000.0,
                    valuation_marks={'EURUSD': {'bid':1.1000,'ask':1.1002,'quote_to_usd_rate':1.0}, 'USDJPY': {'bid':110.00,'ask':110.10,'quote_to_usd_rate':1/110.0,'source_ts':'2019-12-31T00:00:00Z','source_symbol':'USDJPY','source_price':110.0,'direction':'inverse'}})
    # EURCHF cross-currency long (quote CHF, needs USDCHF conversion)
    stage(acct, 'EURCHF|P1-E', 'EURCHF', 'buy', 1000.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURCHF', parent_id=1, local_parent_id=1, order_id='EURCHF|P1-E', local_order_id='P1-E',
                    fill_id='F4', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=1000.0,
                    price=1.0800, bid=1.0798, ask=1.0800, multiplier=1.0, quote_to_usd_rate=1/0.9700,  # USDCHF=0.97
                    fx_source={'source_symbol':'USDCHF','source_date':'2019-12-31','source_price':0.9700,'direction':'inverse'}, event_identity='e4', is_entry=True, initial_allocated_usd=1000.0,
                    valuation_marks={'EURUSD': {'bid':1.1000,'ask':1.1002,'quote_to_usd_rate':1.0}, 'USDJPY': {'bid':110.00,'ask':110.10,'quote_to_usd_rate':1/110.0,'source_ts':'2019-12-31T00:00:00Z','source_symbol':'USDJPY','source_price':110.0,'direction':'inverse'}, 'XAUUSD': {'bid':1499.5,'ask':1500.0,'quote_to_usd_rate':1.0}})

    marks = {
        'EURUSD': {'bid':1.0900,'ask':1.0902},
        'USDJPY': {'bid':109.00,'ask':109.10},
        'XAUUSD': {'bid':1510.0,'ask':1510.5},
        'EURCHF': {'bid':1.0850,'ask':1.0852},
        '_market': {
            'USDJPY': {'2020-01-02': {'close':109.05}, '2019-12-31':{'close':110.0}},
            'USDCHF': {'2020-01-02': {'close':0.9800}, '2019-12-31':{'close':0.9700}},
        },
        '_dates_by_symbol': {'USDJPY':['2019-12-31','2020-01-02'], 'USDCHF':['2019-12-31','2020-01-02']},
    }
    res = acct.record_daily_valuation(date='2020-01-02', marks=marks, ts_utc='2020-01-02T23:59:59Z', valuation_purpose='daily_mark')
    rows = [dict(r) for r in acct.conn.execute("SELECT * FROM position_marks WHERE account_run_id='run1' ORDER BY symbol").fetchall()]
    assert len(rows) == 4
    by = {r['symbol']: r for r in rows}
    # EURUSD short: mark = ask 1.0902, unrealized = -10000*(1.0902-1.1000)*1*1 = 98
    exp_eurusd = -10000.0 * (1.0902 - 1.1000) * 1.0 * 1.0
    assert by['EURUSD']['symbol_bid'] == pytest.approx(1.0900)
    assert by['EURUSD']['symbol_ask'] == pytest.approx(1.0902)
    assert by['EURUSD']['liquidation_mark'] == pytest.approx(1.0902)
    assert by['EURUSD']['unrealized_pnl_usd'] == pytest.approx(exp_eurusd, abs=1e-6)
    # USDJPY short: mark = ask 109.10, fx rate 1/109.05
    exp_usdjpy = -1000.0 * (109.10 - 110.00) * 1.0 * (1/109.05)
    assert by['USDJPY']['symbol_bid'] == pytest.approx(109.00)
    assert by['USDJPY']['symbol_ask'] == pytest.approx(109.10)
    assert by['USDJPY']['liquidation_mark'] == pytest.approx(109.10)
    assert by['USDJPY']['fx_source_symbol'] == 'USDJPY'
    assert by['USDJPY']['fx_source_price'] == pytest.approx(109.05)
    assert by['USDJPY']['unrealized_pnl_usd'] == pytest.approx(exp_usdjpy, abs=1e-6)
    # XAUUSD long multiplier 100: mark=bid 1510.0
    exp_xau = 2.0 * (1510.0 - 1500.0) * 100.0 * 1.0
    assert by['XAUUSD']['multiplier'] == pytest.approx(100.0)
    assert by['XAUUSD']['symbol_bid'] == pytest.approx(1510.0)
    assert by['XAUUSD']['liquidation_mark'] == pytest.approx(1510.0)
    assert by['XAUUSD']['unrealized_pnl_usd'] == pytest.approx(exp_xau, abs=1e-6)
    # EURCHF long cross: mark=bid 1.0850, fx USDCHF 0.98 => rate 1/0.98
    exp_eurchf = 1000.0 * (1.0850 - 1.0800) * 1.0 * (1/0.9800)
    assert by['EURCHF']['symbol_bid'] == pytest.approx(1.0850)
    assert by['EURCHF']['symbol_ask'] == pytest.approx(1.0852)
    assert by['EURCHF']['liquidation_mark'] == pytest.approx(1.0850)
    assert by['EURCHF']['fx_source_symbol'] == 'USDCHF'
    assert by['EURCHF']['fx_source_price'] == pytest.approx(0.9800)
    assert by['EURCHF']['quote_to_usd_rate'] == pytest.approx(1/0.9800)
    assert by['EURCHF']['unrealized_pnl_usd'] == pytest.approx(exp_eurchf, abs=1e-6)

    total_expected = exp_eurusd + exp_usdjpy + exp_xau + exp_eurchf
    assert res['unrealized_usd'] == pytest.approx(total_expected, abs=1e-6)

    # no-fill valuation day: revalue next day with same positions
    marks2 = dict(marks)
    marks2['EURUSD'] = {'bid':1.0910,'ask':1.0912}
    marks2['USDJPY'] = {'bid':109.50,'ask':109.60}
    marks2['XAUUSD'] = {'bid':1505.0,'ask':1505.5}
    marks2['EURCHF'] = {'bid':1.0840,'ask':1.0842}
    marks2['_market'] = {
        'USDJPY': {'2020-01-02': {'close':109.05}, '2020-01-03':{'close':109.55}, '2019-12-31':{'close':110.0}},
        'USDCHF': {'2020-01-02': {'close':0.9800}, '2020-01-03':{'close':0.9750}, '2019-12-31':{'close':0.9700}},
    }
    marks2['_dates_by_symbol'] = {'USDJPY':['2019-12-31','2020-01-02','2020-01-03'], 'USDCHF':['2019-12-31','2020-01-02','2020-01-03']}
    res2 = acct.record_daily_valuation(date='2020-01-03', marks=marks2, ts_utc='2020-01-03T23:59:59Z', valuation_purpose='daily_mark')
    rows2 = [dict(r) for r in acct.conn.execute("SELECT * FROM position_marks WHERE account_run_id='run1' AND ts_utc='2020-01-03T23:59:59Z'").fetchall()]
    assert len(rows2) == 4
    # no duplicate for day2
    acct.record_daily_valuation(date='2020-01-03', marks=marks2, ts_utc='2020-01-03T23:59:59Z', valuation_purpose='daily_mark')
    rows2b = [dict(r) for r in acct.conn.execute("SELECT * FROM position_marks WHERE account_run_id='run1' AND ts_utc='2020-01-03T23:59:59Z'").fetchall()]
    assert len(rows2b) == 4
    acct.close()


def test_defect3_lifecycle_A_B_C_D_E_F(tmp_path):
    # A: ordinary long entry + exit
    p, acct = mk(tmp_path, 'a.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 1.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=1.0, price=1.1, bid=1.0999, ask=1.1, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    stage(acct, 'EURUSD|P1-X', 'EURUSD', 'sell', 1.0, 5, 1, 'exit')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X', fill_id='F2', bar=5,
                    execution_ts_utc='2020-01-05T00:00:00Z', side='sell', qty=1.0, price=1.2, bid=1.2, ask=1.2001, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_exit=True)
    row = dict(acct.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['entry_bar'] == 1 and row['original_entry_bar'] == 1
    assert row['opened_at_utc'] == '2020-01-01T00:00:00Z' and row['original_entry_ts_utc'] == '2020-01-01T00:00:00Z'
    assert row['original_direction'] == 'long' and row['side'] == 'long'
    assert row['state'] == 'CLOSED' and row['final_exit_bar'] == 5
    acct.close()

    # B: ordinary short entry + exit
    p, acct = mk(tmp_path, 'b.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'sell', 1.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=1.0, price=1.1, bid=1.1, ask=1.1001, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    stage(acct, 'EURUSD|P1-X', 'EURUSD', 'buy', 1.0, 5, 1, 'exit')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X', fill_id='F2', bar=5,
                    execution_ts_utc='2020-01-05T00:00:00Z', side='buy', qty=1.0, price=1.0, bid=0.9999, ask=1.0, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_exit=True)
    row = dict(acct.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['original_direction'] == 'short' and row['side'] == 'short'
    assert row['original_entry_bar'] == 1 and row['opened_at_utc'] == '2020-01-01T00:00:00Z'
    assert row['state'] == 'CLOSED'
    acct.close()

    # C: long reversal followed by short momentum and exit
    p, acct = mk(tmp_path, 'c.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0, price=1.1000, bid=1.0999, ask=1.1000, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    # flip close (reversal)
    stage(acct, 'EURUSD|P1-FC', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_close')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-FC', local_order_id='P1-FC', fill_id='F2', bar=3,
                    execution_ts_utc='2020-01-03T00:00:00Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_flip_close=True)
    # momentum open short
    stage(acct, 'EURUSD|P1-MO', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_open')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-MO', local_order_id='P1-MO', fill_id='F3', bar=3,
                    execution_ts_utc='2020-01-03T00:00:01Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e3', is_flip_open=True)
    # final exit of momentum
    stage(acct, 'EURUSD|P1-X', 'EURUSD', 'buy', 10.0, 6, 1, 'exit')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X', fill_id='F4', bar=6,
                    execution_ts_utc='2020-01-06T00:00:00Z', side='buy', qty=10.0, price=1.0800, bid=1.0799, ask=1.0800, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e4', is_exit=True)
    row = dict(acct.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['original_direction'] == 'long'
    assert row['original_entry_bar'] == 1
    assert row['original_entry_ts_utc'] == '2020-01-01T00:00:00Z'
    assert row['opened_at_utc'] == '2020-01-01T00:00:00Z'
    payload = json.loads(row['payload_json'])
    assert payload['original_direction'] == 'long'
    assert row['flip_execution_bar'] == 3
    assert row['momentum_entry_bar'] == 3
    assert row['final_exit_bar'] == 6
    assert row['state'] == 'CLOSED'
    acct.close()


def test_defect3_D_E_F(tmp_path):
    # D: short reversal followed by long momentum and exit
    p, acct = mk(tmp_path, 'd.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'sell', 10.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='sell', qty=10.0, price=1.1000, bid=1.1000, ask=1.1001, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    stage(acct, 'EURUSD|P1-FC', 'EURUSD', 'buy', 10.0, 3, 1, 'flip_close')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-FC', local_order_id='P1-FC', fill_id='F2', bar=3,
                    execution_ts_utc='2020-01-03T00:00:00Z', side='buy', qty=10.0, price=1.1100, bid=1.1099, ask=1.1100, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_flip_close=True)
    stage(acct, 'EURUSD|P1-MO', 'EURUSD', 'buy', 10.0, 3, 1, 'flip_open')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-MO', local_order_id='P1-MO', fill_id='F3', bar=3,
                    execution_ts_utc='2020-01-03T00:00:01Z', side='buy', qty=10.0, price=1.1100, bid=1.1099, ask=1.1100, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e3', is_flip_open=True)
    stage(acct, 'EURUSD|P1-X', 'EURUSD', 'sell', 10.0, 6, 1, 'exit')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-X', local_order_id='P1-X', fill_id='F4', bar=6,
                    execution_ts_utc='2020-01-06T00:00:00Z', side='sell', qty=10.0, price=1.1200, bid=1.1200, ask=1.1201, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e4', is_exit=True)
    row = dict(acct.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['original_direction'] == 'short'
    assert row['original_entry_bar'] == 1
    assert row['original_entry_ts_utc'] == '2020-01-01T00:00:00Z'
    assert row['flip_execution_bar'] == 3
    assert row['momentum_entry_bar'] == 3
    assert row['final_exit_bar'] == 6
    assert row['state'] == 'CLOSED'
    acct.close()

    # E: restart between flip legs
    p, acct = mk(tmp_path, 'e.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0, price=1.1000, bid=1.0999, ask=1.1000, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    stage(acct, 'EURUSD|P1-FC', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_close')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-FC', local_order_id='P1-FC', fill_id='F2', bar=3,
                    execution_ts_utc='2020-01-03T00:00:00Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_flip_close=True)
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    # momentum after restart
    stage(acct2, 'EURUSD|P1-MO', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_open')
    acct2.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-MO', local_order_id='P1-MO', fill_id='F3', bar=3,
                     execution_ts_utc='2020-01-03T00:00:01Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                     fx_source={}, event_identity='e3', is_flip_open=True)
    row = dict(acct2.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['original_direction'] == 'long'
    assert row['original_entry_bar'] == 1
    assert row['original_entry_ts_utc'] == '2020-01-01T00:00:00Z'
    assert row['flip_execution_bar'] == 3
    assert row['momentum_entry_bar'] == 3
    acct2.close()

    # F: rejected momentum opening (duplicate/conflict) preserves original
    p, acct = mk(tmp_path, 'f.db')
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10.0, 1, 1, 'entry')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E', fill_id='F1', bar=1,
                    execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10.0, price=1.1000, bid=1.0999, ask=1.1000, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e1', is_entry=True, initial_allocated_usd=100.0)
    stage(acct, 'EURUSD|P1-FC', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_close')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-FC', local_order_id='P1-FC', fill_id='F2', bar=3,
                    execution_ts_utc='2020-01-03T00:00:00Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e2', is_flip_close=True)
    # attempt momentum open with wrong price on same fill id? create conflict by reusing fill identity differently
    stage(acct, 'EURUSD|P1-MO', 'EURUSD', 'sell', 10.0, 3, 1, 'flip_open')
    acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-MO', local_order_id='P1-MO', fill_id='F3', bar=3,
                    execution_ts_utc='2020-01-03T00:00:01Z', side='sell', qty=10.0, price=1.0900, bid=1.0900, ask=1.0901, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e3', is_flip_open=True)
    # conflicting redelivery of F3 should be rejected and not change parent
    bad = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-MO', local_order_id='P1-MO', fill_id='F3', bar=3,
                    execution_ts_utc='2020-01-03T00:00:01Z', side='sell', qty=999.0, price=9.0, bid=9.0, ask=9.1, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={}, event_identity='e3', is_flip_open=True)
    assert bad['status'] == 'rejected'
    row = dict(acct.conn.execute("SELECT * FROM parent_trades WHERE parent_id=1").fetchone())
    assert row['original_direction'] == 'long'
    assert row['original_entry_bar'] == 1
    assert row['momentum_qty'] == pytest.approx(10.0)
    acct.close()


def test_defect4_future_fx_and_rate_conflict(tmp_path):
    p, acct = mk(tmp_path, 'fx.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    # future FX observation (ts after execution)
    bad = None
    try:
        bad = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                         fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                         price=110.0, bid=109.9, ask=110.0, multiplier=1.0, quote_to_usd_rate=1/110.0,
                         fx_source={'source_symbol':'USDJPY','source_date':'2099-01-01','source_price':110.0,'direction':'inverse'}, event_identity='evt1', is_entry=True, initial_allocated_usd=1000.0)
    except Exception as e:
        bad = {'status':'exception','error':str(e)}
    # should be rejected or exception due to future FX
    if isinstance(bad, dict) and bad.get('status') == 'ok':
        # if accepted, at least must not be silently wrong; but spec requires rejection
        pytest.fail('future FX observation was accepted')
    # state unchanged
    assert acct.cash_usd == pytest.approx(100000.0)
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    acct.close()

import pytest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.account import PortfolioAccount
from qtrading.paper.database import ensure_instrument, stage_order


def mk(tmp_path, name='t.db', run='run1', env='SYNTHETIC_TEST', eq=100000.0):
    p = tmp_path / name
    acct = PortfolioAccount.create(p, environment=env, account_run_id=run, initial_equity_usd=eq)
    return p, acct


def stage(acct, order_id, symbol, side, qty, bar, parent_id, action):
    ensure_instrument(acct.conn, account_run_id=acct.account_run_id, symbol=symbol)
    stage_order(acct.conn, account_run_id=acct.account_run_id, order_id=order_id, symbol=symbol, side=side, qty=qty, bar=bar, parent_id=parent_id, action=action)


def test_case_a_space_separator_future_timestamp_rejected(tmp_path):
    # Case A: space-separated timestamp bypassed old validation
    p, acct = mk(tmp_path, 'a.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                        fx_source={'source_symbol': 'USDJPY', 'source_ts': '2020-01-01 19:00:00Z', 'source_price': 100.0, 'direction': 'inverse'},
                        event_identity='evtA', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    reason = r.get('reason') or r.get('fill', {}).get('reason')
    assert reason in ('invalid_or_future_fx_timestamp', 'incomplete_valuation', 'invalid_or_future_fx_observation')
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    assert acct.cash_usd == pytest.approx(100000.0)
    acct.close()


def test_case_b_missing_non_usd_fx_timestamp_rejected(tmp_path):
    # Case B: no source timestamp or source date
    p, acct = mk(tmp_path, 'b.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                        fx_source={'source_symbol': 'USDJPY', 'source_price': 100.0, 'direction': 'inverse'},
                        event_identity='evtB', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    assert acct.cash_usd == pytest.approx(100000.0)
    acct.close()


def test_case_c_same_day_historical_d1_decision_fx_rejected(tmp_path):
    # Case C: HISTORICAL_REPLAY decision mode must require strictly previous D1 close
    p, acct = mk(tmp_path, 'c.db', env='HISTORICAL_REPLAY')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                        fx_source={'source_symbol': 'USDJPY', 'source_date': '2020-01-01', 'source_price': 100.0,
                                   'direction': 'inverse', 'mode': 'decision'},
                        event_identity='evtC', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    acct.close()

    # previous day should be accepted
    p2, acct2 = mk(tmp_path, 'c2.db', env='HISTORICAL_REPLAY')
    stage(acct2, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r2 = acct2.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                          fill_id='F1', bar=1, execution_ts_utc='2020-01-02T00:00:00Z', side='buy', qty=100.0,
                          price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                          fx_source={'source_symbol': 'USDJPY', 'source_date': '2020-01-01', 'source_price': 100.0,
                                     'direction': 'inverse', 'mode': 'decision'},
                          event_identity='evtC2', is_entry=True, initial_allocated_usd=1000.0)
    assert r2['status'] == 'ok'
    acct2.close()


def test_case_d_future_fx_on_existing_position_mark_rejected(tmp_path):
    # Case D: existing USDJPY position, fresh EURUSD entry, USDJPY mark carries future FX timestamp
    p, acct = mk(tmp_path, 'd.db')
    # open USDJPY first with valid FX
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 10000.0, 1, 1, 'entry')
    r1 = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                         fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10000.0,
                         price=100.00, bid=99.00, ask=99.01, multiplier=1.0, quote_to_usd_rate=0.01,
                         fx_source={'source_symbol': 'USDJPY', 'source_ts': '2019-12-31T00:00:00Z', 'source_price': 100.0, 'direction': 'inverse'},
                         event_identity='evtD1', is_entry=True, initial_allocated_usd=1000.0)
    assert r1['status'] == 'ok'

    # now open EURUSD but provide future FX timestamp for existing USDJPY valuation mark
    stage(acct, 'EURUSD|P1-E', 'EURUSD', 'buy', 10000.0, 1, 1, 'entry')
    r2 = acct.apply_fill(symbol='EURUSD', parent_id=1, local_parent_id=1, order_id='EURUSD|P1-E', local_order_id='P1-E',
                         fill_id='F2', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=10000.0,
                         price=1.1002, bid=1.1000, ask=1.1002, multiplier=1.0, quote_to_usd_rate=1.0,
                         fx_source={'source_symbol': 'USD', 'source_date': '2020-01-01', 'source_price': 1.0, 'direction': 'identity'},
                         event_identity='evtD2', is_entry=True, initial_allocated_usd=1000.0,
                         valuation_marks={'USDJPY': {'bid': 99.00, 'ask': 99.01, 'quote_to_usd_rate': 0.01,
                                                     'source_ts': '2099-01-01T00:00:00Z', 'fx_source_ts': '2099-01-01T00:00:00Z',
                                                     'source_symbol': 'USDJPY', 'source_price': 100.0, 'direction': 'inverse'}})
    assert r2['status'] == 'rejected'
    assert r2['reason'] == 'incomplete_valuation'
    # no financial mutation
    assert acct.conn.execute("SELECT COUNT(*) FROM fills WHERE symbol='EURUSD'").fetchone()[0] == 0
    assert ('EURUSD' not in acct.positions) or abs(acct.positions['EURUSD'].quantity) == 0
    assert acct.cash_usd == pytest.approx(100000.0)
    acct.close()


def test_case_e_contradictory_timestamp_fields_rejected(tmp_path):
    p, acct = mk(tmp_path, 'e.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                        fx_source={'source_symbol': 'USDJPY', 'source_ts': '2019-12-31T19:00:00Z', 'fx_source_ts': '2099-01-01T00:00:00Z',
                                   'source_price': 100.0, 'direction': 'inverse'},
                        event_identity='evtE', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    acct.close()


def test_case_f_incorrect_fx_conversion_rate_rejected(tmp_path):
    p, acct = mk(tmp_path, 'f.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=1.0,
                        fx_source={'source_symbol': 'USDJPY', 'source_ts': '2019-12-31T00:00:00Z', 'source_price': 100.0, 'direction': 'inverse'},
                        event_identity='evtF', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    acct.close()


def test_case_g_timestamp_embedded_in_source_date_rejected(tmp_path):
    p, acct = mk(tmp_path, 'g.db')
    stage(acct, 'USDJPY|P1-E', 'USDJPY', 'buy', 100.0, 1, 1, 'entry')
    r = acct.apply_fill(symbol='USDJPY', parent_id=1, local_parent_id=1, order_id='USDJPY|P1-E', local_order_id='P1-E',
                        fill_id='F1', bar=1, execution_ts_utc='2020-01-01T00:00:00Z', side='buy', qty=100.0,
                        price=100.0, bid=99.99, ask=100.0, multiplier=1.0, quote_to_usd_rate=0.01,
                        fx_source={'source_symbol': 'USDJPY', 'source_date': '2020-01-01T19:00:00Z', 'source_price': 100.0, 'direction': 'inverse'},
                        event_identity='evtG', is_entry=True, initial_allocated_usd=1000.0)
    assert r['status'] == 'rejected'
    assert acct.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0
    acct.close()

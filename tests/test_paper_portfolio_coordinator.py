import json
from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.portfolio import PortfolioCoordinator, PendingAction
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.database import open_database, close_database


def mk(tmp_path, name='p.db', eq=100000.0):
    p = tmp_path / name
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=eq)
    coord = PortfolioCoordinator(acct)
    for sym in ['EURUSD','USDJPY','EURCHF','XAUUSD','AUDCAD']:
        coord.add_instrument(sym)
    return p, acct, coord


def test_multiple_instruments_share_one_account_common_snapshot(tmp_path):
    p, acct, coord = mk(tmp_path)
    # two simultaneous entries at same timestamp
    ts = '2020-01-01T00:00:00Z'
    coord.pending.append(PendingAction(symbol='EURUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E',
        bar=1, execution_ts_utc=ts, bid=1.0999, ask=1.1000, price=1.1000, is_entry=True, local_parent_id=1))
    coord.pending.append(PendingAction(symbol='USDJPY', action='entry', side='sell', parent_id=1, local_order_id='P1-E',
        bar=1, execution_ts_utc=ts, bid=110.00, ask=110.10, price=110.00, is_entry=True, local_parent_id=1))
    fx_quotes = {'USDJPY': 1/110.0}
    fx_sources = {
        'EURUSD': {'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts},
        'USDJPY': {'source_symbol':'USDJPY','source_ts':'2019-12-31T00:00:00Z','source_price':110.0,'direction':'inverse'},
    }
    marks = {
        'EURUSD': {'mark_ts': ts, 'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0},
        'USDJPY': {'mark_ts': ts, 'bid':110.00,'ask':110.10,'quote_to_usd_rate':1/110.0},
    }
    res = coord.process_pending(ts_utc=ts, fx_quotes=fx_quotes, market_marks=marks, fx_sources=fx_sources)
    assert len([r for r in res if r['status']=='ok']) == 2
    # both sized from same $100,000 snapshot / 28
    fills = {r['symbol']: r for r in res if r['status']=='ok'}
    eq = 100000.0
    target = eq/28.0
    eur_qty = target / (1.1000 * 1.0 * 1.0)
    jpy_qty = target / (110.00 * 1.0 * (1/110.0))
    assert fills['EURUSD']['qty'] == pytest.approx(eur_qty)
    assert fills['USDJPY']['qty'] == pytest.approx(jpy_qty)
    assert acct.positions['EURUSD'].quantity > 0
    assert acct.positions['USDJPY'].quantity < 0
    acct.close()


def test_deterministic_input_order_independence(tmp_path):
    # same actions in different input order -> same result
    def run(order):
        p = tmp_path / f'{order}.db'
        acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
        coord = PortfolioCoordinator(acct)
        for sym in ['EURUSD','USDJPY','AUDCAD']:
            coord.add_instrument(sym)
        ts='2020-01-01T00:00:00Z'
        actions = [
            PendingAction(symbol='EURUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts, bid=1.0999, ask=1.1000, price=1.1000, is_entry=True, local_parent_id=1),
            PendingAction(symbol='USDJPY', action='entry', side='sell', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts, bid=110.00, ask=110.10, price=110.00, is_entry=True, local_parent_id=1),
            PendingAction(symbol='AUDCAD', action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts, bid=0.9000, ask=0.9002, price=0.9002, is_entry=True, local_parent_id=1),
        ]
        if order == 'rev':
            actions = list(reversed(actions))
        coord.pending = actions
        fx_quotes={'USDJPY':1/110.0,'AUDCAD':0.75}
        fx_sources={
            'EURUSD':{'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts},
            'USDJPY':{'source_symbol':'USDJPY','source_ts':'2019-12-31T00:00:00Z','source_price':110.0,'direction':'inverse'},
            'AUDCAD':{'source_symbol':'USDCAD','source_ts':'2019-12-31T00:00:00Z','source_price':1.3333333333333333,'direction':'inverse'},
        }
        marks={s:{'mark_ts': ts, 'bid':1.0,'ask':1.0,'quote_to_usd_rate':fx_quotes.get(s,1.0)} for s in ['EURUSD','USDJPY','AUDCAD']}
        marks['EURUSD']={'mark_ts': ts, 'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0}
        marks['USDJPY']={'mark_ts': ts, 'bid':110.0,'ask':110.1,'quote_to_usd_rate':1/110.0}
        marks['AUDCAD']={'mark_ts': ts, 'bid':0.9000,'ask':0.9002,'quote_to_usd_rate':0.75}
        coord.process_pending(ts_utc=ts, fx_quotes=fx_quotes, market_marks=marks, fx_sources=fx_sources)
        snap = {s:(acct.positions[s].quantity, acct.positions[s].avg_entry_price) for s in acct.positions}
        acct.close()
        return snap
    a = run('fwd')
    b = run('rev')
    assert a == b


def test_gross_exposure_cap_binding(tmp_path):
    # Deterministic binding case under implemented semantics:
    # equity_snapshot = cash + unrealized (0 at entry mark==price), gross = notional.
    # equity=1000, cap 1.0x => max gross 1000. 28 fresh entries @ price 1.0 consume 1000.
    # 29th must be rejected by gross_exposure_cap.
    p, acct, coord = mk(tmp_path, eq=1000.0)
    ts = '2020-01-01T00:00:00Z'
    symbols = [f'SYM{i:02d}USD' for i in range(29)]  # all USD-quoted
    for sym in symbols:
        coord.add_instrument(sym)
    for i, sym in enumerate(symbols, start=1):
        coord.pending.append(PendingAction(symbol=sym, action='entry', side='buy', parent_id=i, local_order_id=f'P{i}-E', bar=1, execution_ts_utc=ts,
            bid=1.0, ask=1.0, price=1.0, is_entry=True, local_parent_id=i))
    fx_sources = {s: {'source_symbol': 'USD', 'source_date': '2020-01-01', 'source_price': 1.0, 'direction': 'identity', 'source_ts': ts} for s in symbols}
    marks = {s: {'mark_ts': ts, 'bid': 1.0, 'ask': 1.0, 'quote_to_usd_rate': 1.0, 'quote_to_usd_source_date': '2020-01-01', 'quote_to_usd_source_ts': ts} for s in symbols}
    res = coord.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks, fx_sources=fx_sources)

    accepted = [r for r in res if r.get('status') == 'ok']
    rejected = [r for r in res if r.get('status') == 'rejected']
    assert len(accepted) == 28
    assert len(rejected) == 1
    assert rejected[0]['reason'] == 'gross_exposure_cap'
    assert rejected[0]['symbol'] == symbols[-1]

    gross = sum(abs(pos.quantity) * 1.0 * 1.0 * 1.0 for pos in acct.positions.values())
    assert gross == pytest.approx(1000.0, abs=1e-6)
    assert gross <= 1000.0 + 1e-6
    # each accepted fill sized to equity/28
    for r in accepted:
        assert r['qty'] == pytest.approx(1000.0 / 28.0, abs=1e-6)
    acct.close()

    # Binding partial-cap case: existing gross leaves limited room; next entry is sized down.
    p2 = tmp_path / 'cap_partial.db'
    acct2 = PortfolioAccount.create(p2, environment='SYNTHETIC_TEST', account_run_id='run2', initial_equity_usd=100.0)
    coord2 = PortfolioCoordinator(acct2)
    for sym in ['AAAUSD', 'BBBUSD', 'CCCUSD']:
        coord2.add_instrument(sym)
    # Seed an existing position with 99 USD gross at mark=avg so equity stays ~100.
    from qtrading.paper.database import stage_order
    from qtrading.paper.order_manager import account_order_id
    sym0 = 'AAAUSD'
    oid = account_order_id(sym0, 'P0-E')
    stage_order(acct2.conn, account_run_id='run2', order_id=oid, symbol=sym0, side='buy', qty=99.0, bar=0, parent_id=0, action='entry', status='PENDING')
    acct2.apply_fill(symbol=sym0, parent_id=0, local_parent_id=0, order_id=oid, local_order_id='P0-E',
                     fill_id='F|'+oid+'|0', bar=0, execution_ts_utc='2019-12-31T00:00:00Z', side='buy', qty=99.0,
                     price=1.0, multiplier=1.0, quote_to_usd_rate=1.0,
                     fx_source={'source_symbol':'USD','source_date':'2019-12-31','source_price':1.0,'direction':'identity','source_ts':'2019-12-31T00:00:00Z'},
                     event_identity='E|'+oid+'|F|'+oid+'|0', reason='seed', is_entry=True, initial_allocated_usd=99.0,
                     bid=1.0, ask=1.0, valuation_date='2019-12-31')
    # equity snapshot is 100 (cash 1 + unrealized 0), gross 99, remaining 1. target is 100/28=3.571 -> sized down to 1.
    coord2.pending.append(PendingAction(symbol='BBBUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts,
        bid=1.0, ask=1.0, price=1.0, is_entry=True, local_parent_id=1))
    # third would be rejected (remaining ~0)
    coord2.pending.append(PendingAction(symbol='CCCUSD', action='entry', side='buy', parent_id=2, local_order_id='P2-E', bar=1, execution_ts_utc=ts,
        bid=1.0, ask=1.0, price=1.0, is_entry=True, local_parent_id=2))
    fx_sources2 = {s: {'source_symbol': 'USD', 'source_date': '2020-01-01', 'source_price': 1.0, 'direction': 'identity', 'source_ts': ts} for s in ['AAAUSD','BBBUSD','CCCUSD']}
    marks2 = {s: {'mark_ts': ts, 'bid': 1.0, 'ask': 1.0, 'quote_to_usd_rate': 1.0, 'quote_to_usd_source_date': '2020-01-01', 'quote_to_usd_source_ts': ts} for s in ['AAAUSD','BBBUSD','CCCUSD']}
    res2 = coord2.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks2, fx_sources=fx_sources2)
    accepted2 = [r for r in res2 if r.get('status') == 'ok']
    rejected2 = [r for r in res2 if r.get('status') == 'rejected']
    assert len(accepted2) == 1
    assert accepted2[0]['symbol'] == 'BBBUSD'
    assert accepted2[0]['qty'] == pytest.approx(1.0, abs=1e-6)  # sized down from 3.571 to remaining 1.0
    assert len(rejected2) == 1
    assert rejected2[0]['reason'] == 'gross_exposure_cap'
    gross2 = sum(abs(pos.quantity) * 1.0 * 1.0 * 1.0 for pos in acct2.positions.values())
    assert gross2 == pytest.approx(100.0, abs=1e-6)
    acct2.close()


def test_restart_consistency(tmp_path):
    p, acct, coord = mk(tmp_path)
    ts='2020-01-01T00:00:00Z'
    coord.pending.append(PendingAction(symbol='EURUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts,
        bid=1.0999, ask=1.1000, price=1.1000, is_entry=True, local_parent_id=1))
    fx_sources={'EURUSD':{'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts}}
    marks={'EURUSD':{'mark_ts': ts, 'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0}}
    coord.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks, fx_sources=fx_sources)
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    coord2 = PortfolioCoordinator(acct2)
    coord2.add_instrument('EURUSD')
    # restart should see same position/cash
    assert acct2.cash_usd == pytest.approx(100000.0)
    assert acct2.positions['EURUSD'].quantity > 0
    acct2.close()

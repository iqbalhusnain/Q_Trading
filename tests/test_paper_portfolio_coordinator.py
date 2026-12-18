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
        'EURUSD': {'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0},
        'USDJPY': {'bid':110.00,'ask':110.10,'quote_to_usd_rate':1/110.0},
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
        marks={s:{'bid':1.0,'ask':1.0,'quote_to_usd_rate':fx_quotes.get(s,1.0)} for s in ['EURUSD','USDJPY','AUDCAD']}
        marks['EURUSD']={'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0}
        marks['USDJPY']={'bid':110.0,'ask':110.1,'quote_to_usd_rate':1/110.0}
        marks['AUDCAD']={'bid':0.9000,'ask':0.9002,'quote_to_usd_rate':0.75}
        coord.process_pending(ts_utc=ts, fx_quotes=fx_quotes, market_marks=marks, fx_sources=fx_sources)
        snap = {s:(acct.positions[s].quantity, acct.positions[s].avg_entry_price) for s in acct.positions}
        acct.close()
        return snap
    a = run('fwd')
    b = run('rev')
    assert a == b


def test_gross_exposure_cap_binding(tmp_path):
    # create account with low equity and many entries to hit cap
    p, acct, coord = mk(tmp_path, eq=1000.0)
    ts='2020-01-01T00:00:00Z'
    # 28 instruments worth of entries would be 1000 total target but cap 1.0x = 1000
    # add extra to force cap
    for i, sym in enumerate(['EURUSD','GBPUSD','AUDUSD','NZDUSD','USDJPY']):
        if sym not in coord.instruments:
            coord.add_instrument(sym)
    for sym in ['EURUSD','GBPUSD','AUDUSD','NZDUSD','USDJPY']:
        coord.pending.append(PendingAction(symbol=sym, action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts,
            bid=1.0, ask=1.0, price=1.0, is_entry=True, local_parent_id=1))
    fx_quotes={'USDJPY':0.01}
    fx_sources={s:{'source_symbol':('USDJPY' if s=='USDJPY' else 'USD'),'source_ts':('2019-12-31T00:00:00Z' if s!='USDJPY' else '2019-12-31T00:00:00Z'),'source_price':(100.0 if s=='USDJPY' else 1.0),'direction':('inverse' if s=='USDJPY' else 'identity')} for s in ['EURUSD','GBPUSD','AUDUSD','NZDUSD','USDJPY']}
    marks={s:{'bid':1.0,'ask':1.0,'quote_to_usd_rate':fx_quotes.get(s,1.0)} for s in ['EURUSD','GBPUSD','AUDUSD','NZDUSD','USDJPY']}
    res = coord.process_pending(ts_utc=ts, fx_quotes=fx_quotes, market_marks=marks, fx_sources=fx_sources)
    # total gross notional should not exceed 1000
    gross = 0.0
    for sym, pos in acct.positions.items():
        gross += abs(pos.quantity) * 1.0 * 1.0 * (0.01 if sym=='USDJPY' else 1.0)
    assert gross <= 1000.0 + 1e-6
    acct.close()


def test_restart_consistency(tmp_path):
    p, acct, coord = mk(tmp_path)
    ts='2020-01-01T00:00:00Z'
    coord.pending.append(PendingAction(symbol='EURUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E', bar=1, execution_ts_utc=ts,
        bid=1.0999, ask=1.1000, price=1.1000, is_entry=True, local_parent_id=1))
    fx_sources={'EURUSD':{'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts}}
    marks={'EURUSD':{'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0}}
    coord.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks, fx_sources=fx_sources)
    acct.close()
    acct2 = PortfolioAccount.open(p, account_run_id='run1')
    coord2 = PortfolioCoordinator(acct2)
    coord2.add_instrument('EURUSD')
    # restart should see same position/cash
    assert acct2.cash_usd == pytest.approx(100000.0)
    assert acct2.positions['EURUSD'].quantity > 0
    acct2.close()

import pytest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from qtrading.paper.portfolio import PortfolioCoordinator, PendingAction
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.indicators import HOLD_BARS


def mk(tmp_path, name='r.db'):
    p = tmp_path / name
    acct = PortfolioAccount.create(p, environment='SYNTHETIC_TEST', account_run_id='run1', initial_equity_usd=100000.0)
    coord = PortfolioCoordinator(acct)
    coord.add_instrument('EURUSD')
    return p, acct, coord


def test_on_open_no_pending_action_does_not_crash(tmp_path):
    p, acct, coord = mk(tmp_path)
    res = coord.on_open('EURUSD', {'bar': 0, 'open': 1.1000, 'bid': 1.1000, 'ask': 1.1002, 'ts_utc': '2020-01-01T00:00:00Z'})
    assert res['actions'] == []
    assert coord.pending == []
    acct.close()


def test_entry_syncs_strategy_and_account_state(tmp_path):
    p, acct, coord = mk(tmp_path)
    ts = '2020-01-01T00:00:00Z'
    coord.pending.append(PendingAction(symbol='EURUSD', action='entry', side='buy', parent_id=1, local_order_id='P1-E',
        bar=1, execution_ts_utc=ts, bid=1.0999, ask=1.1000, price=1.1000, is_entry=True, local_parent_id=1))
    fx_sources={'EURUSD':{'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts}}
    marks={'EURUSD':{'bid':1.0999,'ask':1.1000,'quote_to_usd_rate':1.0}}
    res = coord.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks, fx_sources=fx_sources)
    assert len([r for r in res if r['status']=='ok']) == 1
    st = coord.instruments['EURUSD'].st
    pos = acct.positions['EURUSD']
    assert st.state == 'REVERSAL'
    assert st.position_side == 'long'
    assert st.position_qty == pytest.approx(pos.quantity)
    assert pos.quantity == pytest.approx(3246.7532467532465)
    assert st.current_parent_id == 1
    assert st.entry_bar == 1
    assert st.actual_entry_price == pytest.approx(1.1000)
    # canonical holding period: scheduled_exit_bar must not be +2 hack; if missing, set to entry_bar + HOLD_BARS
    assert st.scheduled_exit_bar == 1 + HOLD_BARS
    acct.close()


def test_holding_period_not_two_bars(tmp_path):
    p, acct, coord = mk(tmp_path)
    ts = '2020-01-01T00:00:00Z'
    coord.pending.append(PendingAction(symbol='EURUSD', action='entry', side='sell', parent_id=1, local_order_id='P1-E',
        bar=1, execution_ts_utc=ts, bid=1.1000, ask=1.1001, price=1.1000, is_entry=True, local_parent_id=1))
    fx_sources={'EURUSD':{'source_symbol':'USD','source_date':'2020-01-01','source_price':1.0,'direction':'identity','source_ts':ts}}
    marks={'EURUSD':{'bid':1.1000,'ask':1.1001,'quote_to_usd_rate':1.0}}
    coord.process_pending(ts_utc=ts, fx_quotes={}, market_marks=marks, fx_sources=fx_sources)
    st = coord.instruments['EURUSD'].st
    assert st.scheduled_exit_bar != 3
    assert st.scheduled_exit_bar == 1 + HOLD_BARS
    acct.close()

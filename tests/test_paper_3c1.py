
import json
import pandas as pd
import numpy as np
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
sys.path.insert(0, str(ROOT/'scripts'))

from qtrading.paper.strategy_c import StrategyCInstrument, run_strategy_c_on_series
from scripts.mr_alpha import load_all


def _rows(sym='EURUSD', n=2000):
    data=load_all(); d=data[sym]
    rows=[]
    m=min(n,len(d['close']))
    for i in range(m):
        rows.append({'bar_index':i,'date':str(pd.Timestamp(d['dates'].iloc[i]).date()),
                     'open':float(d['open'][i]),'close':float(d['close'][i]),'spread':float(d['spread'][i]),
                     'high':float(d['high'][i]),'low':float(d['low'][i])})
    return rows


def _make_synthetic_flip_rows():
    # Construct a deterministic series that yields: entry, flip, momentum exit.
    # Uses simple trending/mean-reverting shape with enough bars for indicators.
    rows=[]
    price=100.0
    for i in range(900):
        # create oscillation that triggers cross_sign and regime-friendly ER/VOL patterns
        if i < 300:
            price = 100 + 0.01*i
        elif i < 450:
            price = 103 - 0.05*(i-300)  # down -> cross
        elif i < 600:
            price = 95.5 + 0.06*(i-450) # up -> cross
        else:
            price = 104.5 - 0.01*(i-600)
        o = price
        c = price + (0.02 if i%2==0 else -0.02)
        rows.append({'bar_index':i,'date':f'2020-01-{(i%28)+1:02d}','open':float(o),'close':float(c),'spread':0.02,'high':max(o,c)+0.05,'low':min(o,c)-0.05})
    return rows


def test_canonical_fill_identity_conflict_rejected():
    rows=_rows('EURUSD', 900)
    eng=run_strategy_c_on_series('EURUSD', rows)
    f0 = eng.fills[0]
    bad = dict(order_id=f0['order_id'], fill_id=f0['fill_id'], bar=f0['bar'], side=f0['side'],
               qty=float(f0['qty'])+1.0, price=float(f0['price']), symbol=f0['symbol'], parent_id=f0.get('parent'))
    r = eng.on_fill(bad)
    assert r['status'] == 'rejected'
    assert r['reason'] == 'conflicting_fill_identity'
    # no financial mutation
    assert len([f for f in eng.fills if f['order_id']==f0['order_id']]) == 1


def test_fill_validation_cases():
    rows=_rows('EURUSD', 1200)
    eng=run_strategy_c_on_series('EURUSD', rows)
    f0 = eng.fills[0]
    # identical duplicate = no-op
    ok = dict(order_id=f0['order_id'], fill_id=f0['fill_id'], bar=f0['bar'], side=f0['side'], qty=float(f0['qty']), price=float(f0['price']), symbol=f0['symbol'], parent_id=f0.get('parent'))
    rdup = eng.on_fill(ok)
    assert rdup['status'] == 'duplicate'
    n_before = len(eng.fills)

    # unknown order rejected
    r = eng.on_fill({'order_id':'NOPE','fill_id':'F999','bar':1,'side':'buy','qty':1.0,'price':1.0,'symbol':eng.symbol,'parent_id':1})
    assert r['status'] == 'rejected'
    assert r['reason'] == 'unknown_order_id'

    # new fill ID against already completed order rejected
    r2 = eng.on_fill({'order_id':f0['order_id'],'fill_id':'FNEW','bar':f0['bar'],'side':f0['side'],'qty':float(f0['qty']),'price':float(f0['price']),'symbol':f0['symbol'],'parent_id':f0.get('parent')})
    assert r2['status'] == 'rejected'
    assert r2['reason'] in ('completed_order_new_fill','order_not_pending')
    assert len(eng.fills) == n_before

    # wrong symbol rejected (use a pending-like scenario by creating staged order)
    eng2 = StrategyCInstrument('EURUSD')
    eng2._stage_order('EURUSD|P1-E','EURUSD','buy',1.0,10,{'action':'entry','parent':1})
    bad_sym = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fsym','bar':10,'side':'buy','qty':1.0,'price':1.1,'symbol':'GBPUSD','parent_id':1})
    assert bad_sym['status']=='rejected' and bad_sym['reason']=='symbol_mismatch'
    assert eng2.pending_orders['EURUSD|P1-E']['status']=='pending'

    # wrong direction
    bad_dir = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fdir','bar':10,'side':'sell','qty':-1.0,'price':1.1,'symbol':'EURUSD','parent_id':1})
    assert bad_dir['status']=='rejected' and bad_dir['reason']=='direction_mismatch'

    # wrong quantity
    bad_qty = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fqty','bar':10,'side':'buy','qty':2.0,'price':1.1,'symbol':'EURUSD','parent_id':1})
    assert bad_qty['status']=='rejected' and bad_qty['reason']=='quantity_mismatch'

    # invalid/nonfinite/nonpositive price
    bad_px = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fpx0','bar':10,'side':'buy','qty':1.0,'price':0.0,'symbol':'EURUSD','parent_id':1})
    assert bad_px['status']=='rejected' and bad_px['reason']=='invalid_price'
    bad_px2 = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fpxnan','bar':10,'side':'buy','qty':1.0,'price':float('nan'),'symbol':'EURUSD','parent_id':1})
    assert bad_px2['status']=='rejected' and bad_px2['reason']=='invalid_price'

    # wrong parent
    bad_parent = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Fparent','bar':10,'side':'buy','qty':1.0,'price':1.1,'symbol':'EURUSD','parent_id':999})
    assert bad_parent['status']=='rejected' and bad_parent['reason']=='parent_mismatch'

    # previously rejected order cannot accept fills
    eng2.pending_orders['EURUSD|P1-E']['status'] = 'rejected'
    bad_rej = eng2.on_fill({'order_id':'EURUSD|P1-E','fill_id':'Frej','bar':10,'side':'buy','qty':1.0,'price':1.1,'symbol':'EURUSD','parent_id':1})
    assert bad_rej['status']=='rejected' and bad_rej['reason']=='rejected_order_cannot_accept_fill'


def test_interrupted_flip_after_close_before_momentum_exact_recovery():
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

    # interruption: confirm reversal close only, then crash before momentum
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
    crash_snap=json.loads(json.dumps(eng3.get_state()))

    eng4=StrategyCInstrument('EURUSD')
    eng4.restore_state(crash_snap)
    for row in rows[flip_exec_bar:]:
        eng4.feed_bar(row)
    eng4.force_close_terminal()

    close_rows = [f for f in eng4.fills if f['order_id']==close_order and f['leg']=='flip_close']
    assert len(close_rows) == 1
    mom = [f for f in eng4.fills if f['order_id']==f'EURUSD|P{parent_id}-M']
    assert len(mom) == 1

    ref_ids = [(f['order_id'],f['fill_id'],f['leg'],f['bar'],float(f['price']),float(f['qty']),f['side']) for f in ref.fills if f['parent']==parent_id]
    got_ids = [(f['order_id'],f['fill_id'],f['leg'],f['bar'],float(f['price']),float(f['qty']),f['side']) for f in eng4.fills if f['parent']==parent_id]
    assert got_ids == ref_ids

    rp = ref_parents[ref_parents['parent']==parent_id].iloc[0].to_dict()
    gp = pd.DataFrame(eng4.parents)
    gp = gp[gp['parent']==parent_id].iloc[0].to_dict()
    for k in ['entry_bar','exit_bar','flip_execution_bar','flip_decision_bar','scheduled_exit_bar','original_scheduled_exit_bar','exit_reason','flipped','side']:
        assert str(gp.get(k)) == str(rp.get(k))
    assert abs(float(gp['return_pct']) - float(rp['return_pct'])) < 1e-12
    assert abs(float(gp.get('post_close_equity'))) - 0 >= 0
    # final financial state
    assert abs(eng4.engine.state().equity - ref.engine.state().equity) < 1e-12
    assert abs(eng4.engine.cash - ref.engine.cash) < 1e-12


def test_synthetic_interrupted_flip_public_interface():
    # Synthetic fixture (no private historical data): construct a PENDING_FLIP state, interrupt after
    # reversal close is confirmed but before momentum opens, then recover and continue via public interface.
    eng = StrategyCInstrument('SYN', initial_capital=1.0, account_run_id='synthetic')
    # Seed minimal buffers so engine can process subsequent bars
    for i in range(5):
        eng.feed_bar({'bar_index':i,'date':f'2020-01-0{i+1}','open':100+i,'close':100+i,'spread':0.1,'high':101+i,'low':99+i})
    # Manually place into a deterministic PENDING_FLIP state with a real open long position.
    # Entry fill at bar 5 (simulated via normal engine execution path).
    from qtrading.execution.engine import ExecutionEngine, Order
    eng.engine = ExecutionEngine(initial_capital=1.0, max_leverage=1e9)
    eng.engine.submit(Order('SYN|P1-E','SYN','buy',1.0, submitted_at=4))
    entry_fills = eng.engine.execute(5, 100.0, 100.1)
    eng.pending_orders['SYN|P1-E'] = {'order_id':'SYN|P1-E','symbol':'SYN','side':'buy','qty':1.0,'bar':5,'status':'pending','meta':{'action':'entry','parent':1}}
    for f in entry_fills:
        eng._confirm_sim_fill(f, 1, 4, 'entry', 'entry', 5, original_sched=25)
    eng.st.state = 'PENDING_FLIP'
    eng.st.current_parent_id = 1
    eng.st.original_signal_bar = 4
    eng.st.original_signal_direction = -1
    eng.st.entry_bar = 5
    eng.st.scheduled_exit_bar = 25
    eng.st.flip_decision_bar = 6
    eng.st.position_qty = 1.0
    eng.st.position_side = 'long'
    eng.st.pending_actions = [{'action':'flip','reason':'qualifying_repeat','due_bar':10,'side':None,'qty':None,'parent_id':1,'signal_bar':6,'order_id':'SYN|P1-X'}]

    # Confirm reversal close (fill) but do NOT open momentum => interruption point.
    eng._stage_order('SYN|P1-X','SYN','sell',1.0,10,{'action':'flip_close','parent':1})
    close_fills = eng._simulate_execute('SYN|P1-X','SYN','sell',1.0,10, 101.0, 101.1)
    post_close_equity = eng.engine.state().equity
    for f in close_fills:
        eng._confirm_sim_fill(f, 1, 4, 'flip_close', 'flip_close', 10,
                              flip_decision_bar=6, post_close_equity=post_close_equity,
                              momentum_sizing_price=None, original_sched=25)
    assert eng.engine.pos.quantity == 0
    snap = json.loads(json.dumps(eng.get_state()))

    # Restart
    eng2 = StrategyCInstrument('SYN', initial_capital=1.0, account_run_id='synthetic')
    eng2.restore_state(snap)
    # Continue via public interface: process the flip execution bar open.
    res = eng2.on_session_open({'bar_index':10,'open':101.0,'spread':0.1,'date':'2020-01-11'})
    assert res['status'] == 'ok'
    # momentum should now be opened exactly once; close not duplicated
    mom = [f for f in eng2.fills if f['order_id']=='SYN|P1-M']
    assert len(mom) == 1
    close_rows = [f for f in eng2.fills if f['order_id']=='SYN|P1-X' and f['leg']=='flip_close']
    assert len(close_rows) == 1
    # idempotent: processing same open again should be duplicate/no-op
    res2 = eng2.on_session_open({'bar_index':10,'open':101.0,'spread':0.1,'date':'2020-01-11'})
    assert res2['status'] == 'duplicate'
    assert len([f for f in eng2.fills if f['order_id']=='SYN|P1-X' and f['leg']=='flip_close']) == 1
    assert len([f for f in eng2.fills if f['order_id']=='SYN|P1-M']) == 1


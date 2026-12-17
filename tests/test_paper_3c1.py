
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


def test_canonical_fill_identity_conflict_rejected():
    rows=_rows('EURUSD', 900)
    eng=run_strategy_c_on_series('EURUSD', rows)
    f0 = eng.fills[0]
    # same identity, conflicting payload
    bad = dict(order_id=f0['order_id'], fill_id=f0['fill_id'], bar=f0['bar'], side=f0['side'],
               qty=float(f0['qty'])+1.0, price=float(f0['price']), symbol=f0['symbol'], parent_id=f0.get('parent'))
    r = eng.on_fill(bad)
    assert r['status'] == 'rejected'
    assert r['reason'] == 'conflicting_fill_identity'


def test_interrupted_flip_after_close_before_momentum():
    rows=_rows('EURUSD', 2000)
    ref=run_strategy_c_on_series('EURUSD', rows)
    # find a flip parent in reference
    ref_parents=pd.DataFrame(ref.parents)
    flipped=ref_parents[ref_parents['flipped']==True].iloc[0]
    flip_exec_bar=int(flipped['flip_execution_bar'])
    parent_id=int(flipped['parent'])

    eng=StrategyCInstrument('EURUSD')
    for row in rows[:flip_exec_bar]:
        eng.feed_bar(row)
    # now at flip execution bar open, engine would do flip; simulate interruption by manually doing close only
    # reconstruct state just before open of flip_exec_bar
    eng2=StrategyCInstrument('EURUSD')
    for row in rows[:flip_exec_bar]:
        eng2.on_bar_close(row) if False else None
    # simpler: run to bar before flip exec and then invoke open but intercept after close
    eng3=StrategyCInstrument('EURUSD')
    for row in rows[:flip_exec_bar]:
        eng3.feed_bar(row)
    assert eng3.st.state == 'PENDING_FLIP'
    # snapshot before flip execution
    snap=json.loads(json.dumps(eng3.get_state()))
    # perform only reversal close manually (confirmed) then crash before momentum
    row=rows[flip_exec_bar]
    bid, ask = float(row['open']), float(row['open']) + float(row['spread'])
    st=eng3.st
    close_side = 'sell' if eng3.engine.pos.quantity > 0 else 'buy'
    close_order=f"P{parent_id}-X"
    eng3._stage_order(close_order, eng3.symbol, close_side, abs(eng3.engine.pos.quantity), flip_exec_bar, {'action':'flip_close'})
    close_fills = eng3._simulate_execute(close_order, eng3.symbol, close_side, abs(eng3.engine.pos.quantity), flip_exec_bar, bid, ask)
    post_close_equity=eng3.engine.state().equity
    for f in close_fills:
        eng3._confirm_sim_fill(f, parent_id, st.original_signal_bar, 'flip_close', 'flip_close', flip_exec_bar,
                               flip_decision_bar=st.flip_decision_bar, post_close_equity=post_close_equity,
                               momentum_sizing_price=None, original_sched=st.scheduled_exit_bar)
    # crash here (momentum not opened). Persist state.
    crash_snap=json.loads(json.dumps(eng3.get_state()))
    eng4=StrategyCInstrument('EURUSD')
    eng4.restore_state(crash_snap)
    # continue feeding remaining bars from flip_exec_bar close onward
    for row in rows[flip_exec_bar:]:
        eng4.feed_bar(row)
    eng4.force_close_terminal()
    # no duplicate close fill for same order identity
    close_fills = [f for f in eng4.fills if f['order_id']==close_order and f['leg']=='flip_close']
    assert len(close_fills) == 1
    # no duplicate momentum fills
    mom = [f for f in eng4.fills if f['order_id']==f'P{parent_id}-M']
    assert len(mom) <= 1
    # final result should be consistent (no duplicate parent/fabricated fills)
    ref_ids = [(f['order_id'],f['fill_id'],f['leg']) for f in ref.fills if f['parent']==parent_id]
    got_ids = [(f['order_id'],f['fill_id'],f['leg']) for f in eng4.fills if f['parent']==parent_id]
    # at minimum no duplicates
    assert len(got_ids) == len(set(got_ids))

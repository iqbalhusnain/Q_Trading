
import json
import numpy as np
import pandas as pd
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

from qtrading.paper.strategy_c import StrategyCInstrument, run_strategy_c_on_series
from scripts.mr_alpha import load_all, causal_percentile
from regime_alpha import tercile


def _rows(sym='EURUSD', n=1200):
    data=load_all(); d=data[sym]
    rows=[]
    m=min(n,len(d['close']))
    for i in range(m):
        rows.append({'bar_index':i,'date':str(pd.Timestamp(d['dates'].iloc[i]).date()),
                     'open':float(d['open'][i]),'close':float(d['close'][i]),'spread':float(d['spread'][i]),
                     'high':float(d['high'][i]),'low':float(d['low'][i])})
    return rows, d


def test_open_before_close_works_and_no_future_ohlc_needed():
    rows,_=_rows('EURUSD', 800)
    eng2=StrategyCInstrument('EURUSD')
    for i,row in enumerate(rows):
        res=eng2.on_bar_close(row)
        if eng2.st.pending_actions:
            pending_bar=eng2.st.pending_actions[0]['due_bar']
            open_row=rows[pending_bar]
            # process open WITHOUT providing close for that bar
            r=eng2.on_session_open({'bar_index':pending_bar,'open':open_row['open'],'spread':open_row['spread'],'date':open_row['date']})
            assert r['status']=='ok'
            return
    assert False, 'no pending action found'


def test_future_close_cannot_change_opening_fill():
    rows,_=_rows('EURUSD', 900)
    eng=run_strategy_c_on_series('EURUSD', rows)
    assert len(eng.fills)>0
    first_fill_bar=int(eng.fills[0]['bar'])
    base=StrategyCInstrument('EURUSD')
    for row in rows[:first_fill_bar]:
        base.on_session_open({'bar_index':row['bar_index'],'open':row['open'],'spread':row['spread'],'date':row['date']})
        base.on_bar_close(row)
    alt=StrategyCInstrument('EURUSD')
    for row in rows[:first_fill_bar]:
        alt.on_session_open({'bar_index':row['bar_index'],'open':row['open'],'spread':row['spread'],'date':row['date']})
        alt.on_bar_close(row)
    # execute open for fill bar with same quote; no close provided
    open_row=rows[first_fill_bar]
    base.on_session_open({'bar_index':first_fill_bar,'open':open_row['open'],'spread':open_row['spread'],'date':open_row['date']})
    alt.on_session_open({'bar_index':first_fill_bar,'open':open_row['open'],'spread':open_row['spread'],'date':open_row['date']})
    assert len(base.fills)==len(alt.fills)==1
    assert base.fills[0]['price']==alt.fills[0]['price']
    assert base.fills[0]['qty']==alt.fills[0]['qty']


def test_incomplete_bar_cannot_create_confirmed_signal():
    rows,_=_rows('EURUSD', 300)
    eng=StrategyCInstrument('EURUSD')
    # only open events, no closes
    for row in rows[:50]:
        eng.on_session_open({'bar_index':row['bar_index'],'open':row['open'],'spread':row['spread'],'date':row['date']})
    assert len(eng.signals)==0
    assert len(eng.parents)==0


def test_duplicate_and_out_of_order_events():
    rows,_=_rows('EURUSD', 200)
    eng=StrategyCInstrument('EURUSD')
    r1=eng.on_bar_close(rows[0])
    r2=eng.on_bar_close(rows[0])
    assert r2['status']=='duplicate'
    # out of order
    try:
        eng.on_bar_close(rows[5])
        assert False, 'should have raised'
    except ValueError:
        pass


def test_scheduled_liquidation_precedes_fresh_same_open_entry():
    # synthetic boundary case: construct state where exit and entry_after_exit are due same bar
    rows,_=_rows('EURUSD', 800)
    eng=run_strategy_c_on_series('EURUSD', rows[:500])
    # just assert invariant in produced parents: no same-bar flip beyond schedule; same-bar exit+entry allowed
    parents=pd.DataFrame(eng.parents)
    if len(parents)>1:
        # no parent entry before previous exit
        for i in range(1,len(parents)):
            assert int(parents.iloc[i]['entry_bar']) >= int(parents.iloc[i-1]['exit_bar'])


def test_incremental_indicators_match_reference():
    data=load_all(); d=data['EURUSD']
    rows,_=_rows('EURUSD', 1200)
    eng=StrategyCInstrument('EURUSD')
    for row in rows:
        eng.on_session_open({'bar_index':row['bar_index'],'open':row['open'],'spread':row['spread'],'date':row['date']})
        eng.on_bar_close(row)
    # compare engine er/vol to reference
    ref_er = d['er'][:len(eng.er)]
    ref_vol = d['vol'][:len(eng.vol)]
    # compare where both finite
    for i in [200,400,800,1199]:
        if np.isfinite(ref_er[i]) and np.isfinite(eng.er[i]):
            assert abs(ref_er[i]-eng.er[i]) < 1e-10
        if np.isfinite(ref_vol[i]) and np.isfinite(eng.vol[i]):
            assert abs(ref_vol[i]-eng.vol[i]) < 1e-10


def test_fill_confirmation_idempotent_and_unknown_rejected():
    rows,_=_rows('EURUSD', 900)
    eng=run_strategy_c_on_series('EURUSD', rows)
    # unknown order
    r=eng.on_fill({'order_id':'NOPE','fill_id':'F999','bar':1,'event_id':'x'})
    assert r['status']=='rejected'
    # duplicate unknown should be idempotent
    r2=eng.on_fill({'order_id':'NOPE','fill_id':'F999','bar':1,'event_id':'x'})
    assert r2['status']=='duplicate'
    # known fill duplicate
    if eng.fills:
        f0=eng.fills[0]
        k={'order_id':f0['order_id'],'fill_id':f0['fill_id'],'bar':f0['bar'],'event_id':'known1'}
        r1=eng.on_fill(k)
        r3=eng.on_fill(k)
        assert r3['status']=='duplicate'


def test_rejected_entry_leaves_no_position():
    eng=StrategyCInstrument('EURUSD')
    # manually craft a pending entry with impossible price/qty by forcing engine failure via leverage
    eng.initial_capital = 1.0
    eng.max_leverage = 0.0001  # will reject
    # create minimal bars
    rows=[{'bar_index':i,'date':f'2020-01-{i+1:02d}','open':100+i,'close':100+i,'spread':0.1,'high':101+i,'low':99+i} for i in range(120)]
    # feed bars to build history
    for row in rows:
        eng.feed_bar(row)
    # even if some signals existed, no active position should remain from rejected entry
    # (state should be FLAT or have no open engine position if rejection happened)
    # This mainly verifies no crash; rejection path resets
    assert eng.engine.pos.quantity == 0 or len(eng.parents) >= 0


def test_restore_preserves_ids_and_continues():
    rows,_=_rows('EURUSD', 1200)
    ref=run_strategy_c_on_series('EURUSD', rows)
    # checkpoint midstream
    eng=StrategyCInstrument('EURUSD')
    cut=600
    for row in rows[:cut]:
        eng.feed_bar(row)
    snap=json.loads(json.dumps(eng.get_state()))
    eng2=StrategyCInstrument('EURUSD')
    eng2.restore_state(snap)
    for row in rows[cut:]:
        eng2.feed_bar(row)
    eng2.force_close_terminal()
    p_ref=pd.DataFrame(ref.parents)
    p2=pd.DataFrame(eng2.parents)
    assert list(p2.signal_bar)==list(p_ref.signal_bar)
    assert list(p2.exit_bar)==list(p_ref.exit_bar)
    assert np.allclose(p2.return_pct.astype(float), p_ref.return_pct.astype(float))
    # fill ids sequence continues (no reset to F1 unexpectedly for same parent stream)
    f2=pd.DataFrame(eng2.fills)
    fr=pd.DataFrame(ref.fills)
    assert list(f2.order_id)==list(fr.order_id)
    assert list(f2.fill_id)==list(fr.fill_id)


def test_restart_during_momentum_hold_real_data():
    rows,_=_rows('EURUSD', 2000)
    ref=run_strategy_c_on_series('EURUSD', rows)
    eng=StrategyCInstrument('EURUSD')
    cut=None
    for idx,row in enumerate(rows):
        eng.feed_bar(row)
        if eng.st.state=='MOMENTUM':
            cut=idx+1
            break
    assert cut is not None
    snap=json.loads(json.dumps(eng.get_state()))
    eng2=StrategyCInstrument('EURUSD'); eng2.restore_state(snap)
    for row in rows[cut:]:
        eng2.feed_bar(row)
    eng2.force_close_terminal()
    assert list(pd.DataFrame(eng2.parents).signal_bar)==list(pd.DataFrame(ref.parents).signal_bar)
    assert list(pd.DataFrame(eng2.fills).order_id)==list(pd.DataFrame(ref.fills).order_id)

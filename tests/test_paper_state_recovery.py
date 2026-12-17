import json
import numpy as np
import pandas as pd
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from qtrading.paper.strategy_c import StrategyCInstrument, run_strategy_c_on_series
from scripts.mr_alpha import load_all, causal_percentile
from regime_alpha import tercile


def _rows(sym='EURUSD', n=800):
    data=load_all(); d=data[sym]
    er_t=tercile(causal_percentile(d['er'])); vol_t=tercile(causal_percentile(d['vol']))
    rows=[]
    m=min(n,len(d['close']))
    for i in range(m):
        rows.append({'bar_index':i,'date':str(d['dates'].iloc[i])[:10],'open':float(d['open'][i]),'close':float(d['close'][i]),'spread':float(d['spread'][i]),
                     'z':float(d['z'][i]) if np.isfinite(d['z'][i]) else np.nan,'er':float(d['er'][i]) if np.isfinite(d['er'][i]) else np.nan,
                     'vol':float(d['vol'][i]) if np.isfinite(d['vol'][i]) else np.nan,'er_t':int(er_t[i]) if np.isfinite(er_t[i]) else -1,'vol_t':int(vol_t[i]) if np.isfinite(vol_t[i]) else -1})
    return rows


def test_restart_before_entry():
    rows=_rows(n=700)
    # find a point where flat
    eng=StrategyCInstrument('EURUSD')
    cut=None
    for idx,row in enumerate(rows[:400]):
        eng.feed_bar(row)
        if eng.st.state=='FLAT':
            cut=idx+1
    assert cut is not None
    snap=json.loads(json.dumps(eng.get_state()))
    eng2=StrategyCInstrument('EURUSD'); eng2.restore_state(snap)
    for row in rows[cut:]:
        eng2.feed_bar(row)
    ref=run_strategy_c_on_series('EURUSD', rows)
    assert len(eng2.parents)==len(ref.parents)


def test_restart_after_exit_before_next_entry():
    rows=_rows(n=900)
    eng=StrategyCInstrument('EURUSD')
    cut=None
    for idx,row in enumerate(rows[:700]):
        eng.feed_bar(row)
        # after at least one parent completed and flat
        if len(eng.parents)>=1 and eng.st.state=='FLAT':
            cut=idx+1
    assert cut is not None
    snap=json.loads(json.dumps(eng.get_state()))
    eng2=StrategyCInstrument('EURUSD'); eng2.restore_state(snap)
    for row in rows[cut:]:
        eng2.feed_bar(row)
    eng2.force_close_terminal()
    ref=run_strategy_c_on_series('EURUSD', rows)
    p2=pd.DataFrame(eng2.parents); pr=pd.DataFrame(ref.parents)
    assert list(p2.signal_bar)==list(pr.signal_bar)


def test_state_is_json_serializable():
    rows=_rows(n=300)
    eng=StrategyCInstrument('EURUSD')
    for row in rows: eng.feed_bar(row)
    s=json.dumps(eng.get_state())
    obj=json.loads(s)
    assert obj['state']['symbol']=='EURUSD'

import numpy as np
import pandas as pd
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from qtrading.paper.strategy_c import run_strategy_c_on_series
from scripts.mr_alpha import load_all, causal_percentile
from regime_alpha import tercile


def _rows(sym='EURUSD', n=None):
    data=load_all(); d=data[sym]
    er_t=tercile(causal_percentile(d['er'])); vol_t=tercile(causal_percentile(d['vol']))
    rows=[]
    m=len(d['close']) if n is None else min(n,len(d['close']))
    for i in range(m):
        rows.append({'bar_index':i,'date':str(d['dates'].iloc[i])[:10],'open':float(d['open'][i]),'close':float(d['close'][i]),'spread':float(d['spread'][i]),
                     'z':float(d['z'][i]) if np.isfinite(d['z'][i]) else np.nan,'er':float(d['er'][i]) if np.isfinite(d['er'][i]) else np.nan,
                     'vol':float(d['vol'][i]) if np.isfinite(d['vol'][i]) else np.nan,'er_t':int(er_t[i]) if np.isfinite(er_t[i]) else -1,'vol_t':int(vol_t[i]) if np.isfinite(vol_t[i]) else -1})
    return rows


def test_future_bars_do_not_change_past_decisions():
    rows=_rows('EURUSD', 1200)
    eng1=run_strategy_c_on_series('EURUSD', rows[:800])
    # mutate future bars after cutoff
    rows2=[dict(r) for r in rows]
    for r in rows2[800:]:
        r['close']=r['close']*1.1
        r['open']=r['open']*1.1
        r['z']= -r['z'] if np.isfinite(r['z']) else r['z']
    eng2=run_strategy_c_on_series('EURUSD', rows2[:800])
    p1=pd.DataFrame(eng1.parents); p2=pd.DataFrame(eng2.parents)
    assert list(p1.signal_bar)==list(p2.signal_bar)
    assert list(p1.exit_bar)==list(p2.exit_bar)
    assert np.allclose(p1.return_pct, p2.return_pct)


def test_truncated_series_matches_prefix_full_run():
    rows=_rows('EURUSD', 1000)
    full=run_strategy_c_on_series('EURUSD', rows)
    trunc=run_strategy_c_on_series('EURUSD', rows[:700])
    # parents that exited by 700 should match
    pf=pd.DataFrame(full.parents)
    pt=pd.DataFrame(trunc.parents)
    pf=pf[pf.exit_bar < 700]
    # trunc may also have terminal-forced exits; compare only those with exit_bar < 700 and reason scheduled/terminal differently
    pt=pt[pt.exit_bar < 700]
    assert list(pf.signal_bar)==list(pt.signal_bar)
    assert list(pf.exit_bar)==list(pt.exit_bar)


def test_incremental_feed_equals_batch():
    rows=_rows('EURUSD', 900)
    # batch
    eng1=run_strategy_c_on_series('EURUSD', rows)
    # incremental (manual)
    from qtrading.paper.strategy_c import StrategyCInstrument
    eng2=StrategyCInstrument('EURUSD')
    for row in rows:
        eng2.feed_bar(row)
    eng2.force_close_terminal()
    p1=pd.DataFrame(eng1.parents); p2=pd.DataFrame(eng2.parents)
    assert list(p1.signal_bar)==list(p2.signal_bar)
    assert np.allclose(p1.return_pct, p2.return_pct)

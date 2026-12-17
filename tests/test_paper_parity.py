import json, os, subprocess, sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def test_paper_outputs_match_reference():
    out = ROOT / 'results' / 'paper_trading_3b'
    ref = ROOT / 'results' / 'strategy_execution_v2'
    if not (out / 'paper_c_parents.csv').exists():
        # generate if missing
        env = os.environ.copy()
        env['PYTHONPATH'] = str(ROOT/'src') + os.pathsep + str(ROOT/'scripts')
        subprocess.check_call([sys.executable, str(ROOT/'scripts'/'replay_paper_strategy_c.py')], cwd=str(ROOT), env=env)
    p=pd.read_csv(out/'paper_c_parents.csv')
    r=pd.read_csv(ref/'c_parents.csv')
    assert len(p)==439
    assert int(p['flipped'].sum())==163
    assert int((~p['flipped'].astype(bool)).sum())==276
    f=pd.read_csv(out/'paper_c_fills.csv')
    assert len(f)==1204
    m=r.merge(p,on=['symbol','signal_bar'],suffixes=('_ref','_paper'))
    assert len(m)==439
    assert (m['entry_bar_ref']==m['entry_bar_paper']).all()
    assert (m['exit_bar_ref']==m['exit_bar_paper']).all()
    assert (m['scheduled_exit_bar_ref']==m['scheduled_exit_bar_paper']).all()
    assert (m['initial_side_ref']==m['initial_side_paper']).all()
    assert (m['flipped_ref'].astype(bool)==m['flipped_paper'].astype(bool)).all()
    diff=(m['return_pct_paper']-m['return_pct_ref']).abs()
    assert float(diff.max()) <= 1e-8

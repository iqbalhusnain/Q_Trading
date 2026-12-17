import json, subprocess, sys, os, shutil
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
VERIFIER = ROOT / "scripts" / "check_paper_strategy_c.py"


def run_verifier(out_dir, ref_dir=None):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + str(ROOT / "scripts")
    cmd = [sys.executable, str(VERIFIER), "--out-dir", str(out_dir)]
    if ref_dir is not None:
        cmd += ["--ref-dir", str(ref_dir)]
    return subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)


def make_clean(tmp_path):
    out = tmp_path / "out"
    ref = tmp_path / "ref"
    out.mkdir(); ref.mkdir()
    src = ROOT / "results" / "paper_trading_3b"
    refsrc = ROOT / "results" / "strategy_execution_v2"
    shutil.copy(src / "paper_c_parents.csv", out / "paper_c_parents.csv")
    shutil.copy(src / "paper_c_fills.csv", out / "paper_c_fills.csv")
    shutil.copy(refsrc / "c_parents.csv", ref / "c_parents.csv")
    shutil.copy(refsrc / "c_fills.csv", ref / "c_fills.csv")
    return out, ref


def corrupt_and_run(tmp_path, mutate_fn):
    out, ref = make_clean(tmp_path)
    p = pd.read_csv(out / "paper_c_parents.csv")
    f = pd.read_csv(out / "paper_c_fills.csv")
    mutate_fn(p, f)
    p.to_csv(out / "paper_c_parents.csv", index=False)
    f.to_csv(out / "paper_c_fills.csv", index=False)
    return run_verifier(out, ref)


def test_clean_fixture_passes(tmp_path):
    out, ref = make_clean(tmp_path)
    r = run_verifier(out, ref)
    assert r.returncode == 0, r.stdout + r.stderr


def test_corrupt_parent_key_fails(tmp_path):
    def m(p,f): p.loc[0,'signal_bar'] = int(p.loc[0,'signal_bar']) + 999999
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_entry_bar_fails(tmp_path):
    def m(p,f): p.loc[0,'entry_bar'] = int(p.loc[0,'entry_bar']) + 1
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_repeat_decision_bar_fails(tmp_path):
    def m(p,f):
        idx = p[p['flipped'].astype(bool)].index[0]
        p.loc[idx,'repeat_bar'] = int(p.loc[idx,'repeat_bar']) + 1
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_flip_execution_bar_fails(tmp_path):
    def m(p,f):
        idx = p[p['flipped'].astype(bool)].index[0]
        p.loc[idx,'flip_execution_bar'] = int(p.loc[idx,'flip_execution_bar']) + 1
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_exit_bar_fails(tmp_path):
    def m(p,f): p.loc[0,'exit_bar'] = int(p.loc[0,'exit_bar']) + 1
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_momentum_qty_fails(tmp_path):
    def m(p,f):
        idx = f[f['leg']=='flip_open'].index[0]
        f.loc[idx,'qty'] = float(f.loc[idx,'qty']) * 1.1
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_execution_price_fails(tmp_path):
    def m(p,f): f.loc[0,'price'] = float(f.loc[0,'price']) + 0.01
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_bid_ask_side_fails(tmp_path):
    def m(p,f):
        idx = f[f['side']=='buy'].index[0]
        f.loc[idx,'side'] = 'sell'
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_post_close_equity_fails(tmp_path):
    def m(p,f):
        idx = f[f['leg']=='flip_open'].index[0]
        f.loc[idx,'post_close_equity'] = float(f.loc[idx,'post_close_equity']) * 0.5
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_cash_balance_fails(tmp_path):
    def m(p,f): f.loc[0,'cash_after'] = float(f.loc[0,'cash_after']) + 10
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_corrupt_fill_ordering_fails(tmp_path):
    def m(p,f):
        # swap first two rows
        a = f.iloc[0].copy(); b = f.iloc[1].copy()
        f.iloc[0] = b; f.iloc[1] = a
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_missing_fill_fails(tmp_path):
    def m(p,f):
        idx = f.index[10]
        f.drop(index=idx, inplace=True)
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_duplicate_fill_fails(tmp_path):
    def m(p,f):
        dup = f.iloc[[0]].copy()
        f2 = pd.concat([f.iloc[:1], dup, f.iloc[1:]], ignore_index=True)
        f.drop(f.index, inplace=True)
        for c in f2.columns: pass
        # replace via reassign hack
        f._update_inplace = None
        return f2
    # handle differently
    out, ref = make_clean(tmp_path)
    p = pd.read_csv(out / "paper_c_parents.csv")
    f = pd.read_csv(out / "paper_c_fills.csv")
    f = pd.concat([f.iloc[[0]], f], ignore_index=True)
    p.to_csv(out / "paper_c_parents.csv", index=False)
    f.to_csv(out / "paper_c_fills.csv", index=False)
    r = run_verifier(out, ref)
    assert r.returncode != 0


def test_missing_required_numeric_column_fails(tmp_path):
    out, ref = make_clean(tmp_path)
    p = pd.read_csv(out / "paper_c_parents.csv")
    f = pd.read_csv(out / "paper_c_fills.csv")
    f = f.drop(columns=["price"])
    p.to_csv(out / "paper_c_parents.csv", index=False)
    f.to_csv(out / "paper_c_fills.csv", index=False)
    r = run_verifier(out, ref)
    assert r.returncode != 0


def test_nan_or_infinite_quantity_fails(tmp_path):
    def m(p,f): f.loc[0,'qty'] = np.nan
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_incorrect_return_fails(tmp_path):
    def m(p,f): p.loc[0,'return_pct'] = float(p.loc[0,'return_pct']) + 1.0
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0


def test_incorrect_position_direction_fails(tmp_path):
    def m(p,f): p.loc[0,'initial_side'] = 'short' if p.loc[0,'initial_side']=='long' else 'long'
    r = corrupt_and_run(tmp_path, m); assert r.returncode != 0

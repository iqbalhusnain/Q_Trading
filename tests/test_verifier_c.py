"""Standalone C verifier accepts clean ledgers and rejects corrupted copies."""
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "strategy_execution_v2"
VERIFIER = ROOT / "scripts" / "check_strategy_c.py"
FILES = ("a_parents.csv", "a_fills.csv", "c_parents.csv", "c_fills.csv", "c_signals.csv")


def _copy(tmp_path):
    dst = tmp_path / "results"
    dst.mkdir()
    for name in FILES:
        src = RESULTS / name
        if src.exists():
            shutil.copy(src, dst / name)
    # matched benchmark is read from repo fixed path by verifier; verifier uses ROOT-relative path.
    return dst


def _run(dst):
    return subprocess.run([sys.executable, str(VERIFIER), "--results", str(dst)],
                          capture_output=True, text=True)


def test_verifier_accepts_clean_copy(tmp_path):
    proc = _run(_copy(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _flip_parent(fills):
    # parent with 4 fills
    counts = fills.groupby(["symbol", "parent"]).size()
    key = counts[counts == 4].index[0]
    return key


def test_rejects_wrong_momentum_quantity(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "c_fills.csv")
    sym, parent = _flip_parent(f)
    mask = (f.symbol == sym) & (f.parent == parent) & (f.leg == "flip_open")
    idx = f.index[mask][0]
    f.loc[idx, "qty"] = float(f.loc[idx, "qty"]) * 0.5
    # also adjust cash/equity_after to keep file internally plausible-ish? verifier should catch qty mismatch regardless
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_missing_flip_leg(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "c_fills.csv")
    sym, parent = _flip_parent(f)
    mask = (f.symbol == sym) & (f.parent == parent) & (f.leg == "flip_open")
    f = f.drop(index=f.index[mask][0])
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_corrupted_execution_price(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "c_fills.csv")
    sym, parent = _flip_parent(f)
    mask = (f.symbol == sym) & (f.parent == parent) & (f.leg == "flip_close")
    idx = f.index[mask][0]
    f.loc[idx, "price"] = float(f.loc[idx, "price"]) + 0.01
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_momentum_open_before_reversal_close(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "c_fills.csv")
    sym, parent = _flip_parent(f)
    m = f[(f.symbol == sym) & (f.parent == parent)]
    close_idx = m.index[m.leg == "flip_close"][0]
    open_idx = m.index[m.leg == "flip_open"][0]
    # swap the two rows' fill order by swapping fill_ids / leg positions
    a = f.loc[close_idx].copy()
    b = f.loc[open_idx].copy()
    # swap full rows but keep index positions to simulate wrong ordering
    for col in f.columns:
        f.loc[close_idx, col] = b[col]
        f.loc[open_idx, col] = a[col]
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_early_momentum_liquidation(tmp_path):
    dst = _copy(tmp_path)
    p = pd.read_csv(dst / "c_parents.csv")
    # pick a flipped parent and make exit earlier than scheduled
    flipped = p[p["flipped"] == True].iloc[0]
    mask = (p.symbol == flipped.symbol) & (p.parent == flipped.parent)
    p.loc[mask, "exit_bar"] = int(flipped["entry_bar"]) + 5
    p.loc[mask, "exit_reason"] = "early_exit"
    p.to_csv(dst / "c_parents.csv", index=False)
    # also adjust fills exit bar to be internally consistent? still should be rejected by rule
    f = pd.read_csv(dst / "c_fills.csv")
    fmask = (f.symbol == flipped.symbol) & (f.parent == flipped.parent) & (f.leg == "exit")
    f.loc[fmask, "bar"] = int(flipped["entry_bar"]) + 5
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_duplicated_parent_key(tmp_path):
    dst = _copy(tmp_path)
    p = pd.read_csv(dst / "c_parents.csv")
    pd.concat([p, p.iloc[[0]]], ignore_index=True).to_csv(dst / "c_parents.csv", index=False)
    assert _run(dst).returncode != 0


def test_rejects_displaced_parent_key(tmp_path):
    dst = _copy(tmp_path)
    p = pd.read_csv(dst / "c_parents.csv")
    # change one parent's signal_bar to a non-existent key (displaced from A)
    p.loc[0, "signal_bar"] = 999999
    p.to_csv(dst / "c_parents.csv", index=False)
    # also change fills to keep join consistent
    f = pd.read_csv(dst / "c_fills.csv")
    sym0, par0 = p.loc[0, "symbol"], p.loc[0, "parent"]
    # original was row 0 before change - easier use second row
    p2 = pd.read_csv(dst / "c_parents.csv")
    # fix: adjust fills for that parent
    fmask = (f.symbol == sym0) & (f.parent == par0)
    f.loc[fmask, "signal_bar"] = 999999
    f.to_csv(dst / "c_fills.csv", index=False)
    assert _run(dst).returncode != 0

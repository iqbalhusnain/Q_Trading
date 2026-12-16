"""The standalone A/B verifier accepts the committed ledgers and rejects damage."""
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results" / "strategy_execution_v2"
VERIFIER = ROOT / "scripts" / "check_strategy_ab.py"
FILES = ("a_parents.csv", "a_fills.csv", "b_parents.csv", "b_fills.csv",
         "b_attribution_summary.csv")


def _copy(tmp_path):
    dst = tmp_path / "results"
    dst.mkdir()
    for name in FILES:
        shutil.copy(RESULTS / name, dst / name)
    return dst


def _run(dst):
    return subprocess.run([sys.executable, str(VERIFIER), "--results", str(dst)],
                          capture_output=True, text=True)


def test_verifier_accepts_clean_copy(tmp_path):
    proc = _run(_copy(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_verifier_rejects_corrupted_fill_price(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "b_fills.csv")
    f.loc[0, "price"] += 0.001
    f.to_csv(dst / "b_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_verifier_rejects_missing_exit(tmp_path):
    dst = _copy(tmp_path)
    f = pd.read_csv(dst / "b_fills.csv")
    f.drop(index=f.index[f["leg"] == "exit"][0]).to_csv(dst / "b_fills.csv", index=False)
    assert _run(dst).returncode != 0


def test_verifier_rejects_duplicate_parent(tmp_path):
    dst = _copy(tmp_path)
    p = pd.read_csv(dst / "b_parents.csv")
    pd.concat([p, p.iloc[[0]]], ignore_index=True).to_csv(dst / "b_parents.csv", index=False)
    assert _run(dst).returncode != 0

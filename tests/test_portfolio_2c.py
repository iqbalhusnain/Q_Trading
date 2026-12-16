from pathlib import Path
import shutil
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "portfolio_2c"


def test_verifier_reconstructs_and_detects_corruption():
    # run verifier as script (it asserts internally)
    import subprocess, sys
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_portfolio_2c.py")], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + "\n" + r.stderr
    assert "CORRUPTION TEST: PASS" in r.stdout

    # explicit corruption case: bad conversion rate on exported fx causes mismatch
    tmp = ROOT / "results" / "portfolio_2c" / "_tmp_corrupt"
    tmp.mkdir(exist_ok=True)
    try:
        for name in ["c_fills_usd.csv", "c_fx.csv", "c_daily.csv"]:
            shutil.copy(OUT / name, tmp / name)
        fx = pd.read_csv(tmp / "c_fx.csv")
        mask = fx["symbol"] == "AUDJPY"
        idx = fx[mask].index[-1]
        fx.loc[idx, "rate"] = float(fx.loc[idx, "rate"]) * 1.25
        fx.to_csv(tmp / "c_fx.csv", index=False)
        r2 = subprocess.run([sys.executable, "-c",
            "import sys; sys.path.insert(0,'scripts'); from check_portfolio_2c import reconstruct_from_fills; "
            f"reconstruct_from_fills(r'{tmp/'c_fills_usd.csv'}', r'{tmp/'c_fx.csv'}', r'{tmp/'c_daily.csv'}')"],
            cwd=ROOT, capture_output=True, text=True)
        assert r2.returncode != 0
        assert "AssertionError" in (r2.stdout + r2.stderr)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

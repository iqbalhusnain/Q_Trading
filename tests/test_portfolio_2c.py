from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "portfolio_2c"


def test_verifier_reconstructs_and_detects_corruption():
    # run verifier as script (it asserts internally)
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
            f"reconstruct_from_fills(r'{tmp / 'c_fills_usd.csv'}', r'{tmp / 'c_fx.csv'}', r'{tmp / 'c_daily.csv'}')"], cwd=ROOT, capture_output=True, text=True)
        assert r2.returncode != 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_same_day_close_fx_asset_change_does_not_affect_opening_quantities():
    # Acceptance evidence: changing only same-day closing FX and asset prices must not
    # affect earlier opening quantities, fills, and realized USD cash flows.
    sys.path.insert(0, str(ROOT / "scripts"))
    from mr_alpha import load_all
    from portfolio_replay_2c import build_market, replay_strategy

    data = load_all()
    market, calendar = build_market(data)
    fills_df = pd.read_csv(ROOT / "results" / "strategy_execution_v2" / "a_fills.csv")
    parents_df = pd.read_csv(ROOT / "results" / "strategy_execution_v2" / "a_parents.csv")

    f0, d0, _, _ = replay_strategy("A", fills_df, parents_df, market, calendar)

    # Perturb same-day closes on a known multi-entry day (2025-04-06): change FX source
    # (USDCAD, USDJPY, USDCHF) and asset close/ask prices. Do NOT touch prior days.
    market2, _ = build_market(data)
    day = "2025-04-06"
    for sym, factor in [("USDCAD", 1.35), ("USDJPY", 0.82), ("USDCHF", 1.20)]:
        bar = market2[sym][day]
        bar["close"] = bar["close"] * factor
        bar["bid"] = bar["close"]
        bar["ask"] = bar["close"] + bar["spread"]
    for sym, factor in [("AUDCAD", 1.10), ("AUDUSD", 0.90), ("NZDJPY", 1.15)]:
        bar = market2[sym][day]
        bar["close"] = bar["close"] * factor
        bar["bid"] = bar["close"]
        bar["ask"] = bar["close"] + bar["spread"]

    f1, d1, _, _ = replay_strategy("A", fills_df, parents_df, market2, calendar)

    cols = ["symbol", "parent", "leg", "qty", "price", "realized_usd", "cash_after", "fx_rate_quote_to_usd"]
    before = f0[f0["date"] < day][cols].reset_index(drop=True)
    before1 = f1[f1["date"] < day][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(before1, before, check_exact=False, rtol=0, atol=1e-9)

    # Opening quantities/fills/cashflows on the day itself must also be identical
    # (decision uses previous closes; fills are frozen ledger prices).
    day0 = f0[f0["date"] == day][cols].reset_index(drop=True)
    day1 = f1[f1["date"] == day][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(day1[["symbol","parent","leg","qty","price","realized_usd"]], day0[["symbol","parent","leg","qty","price","realized_usd"]], check_exact=False, rtol=0, atol=1e-9)
    # cash_after on entries should also match since qty/rate used for sizing was prev-close based
    pd.testing.assert_series_equal(day1["cash_after"], day0["cash_after"], check_exact=False, rtol=0, atol=1e-6)

    # But end-of-day mark equity should differ because same-day closes changed (marks use same-day).
    eq0 = float(d0.loc[d0["date"] == day, "equity_usd"].iloc[0])
    eq1 = float(d1.loc[d1["date"] == day, "equity_usd"].iloc[0])
    assert abs(eq0 - eq1) > 1.0, (eq0, eq1)

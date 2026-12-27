"""Multi-calendar production replay and independent verification on synthetic bars."""
from pathlib import Path
import sqlite3
import sys
from contextlib import closing

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from scripts.check_paper_account import verify, Unverifiable
from scripts.demo_paper_portfolio import BARS, extract_ledger, compare_ledgers
from scripts.replay_paper_account import replay, RUN, CHECKS
from qtrading.paper.history import Calendar, LastMarket
from tp_svr_replication import causal_spread


def frames():
    histories = {}
    for s in ("EURUSD", "XAUUSD", "USDJPY"):
        frame = pd.DataFrame(BARS[s][:795])
        index = frame.index
        # USDJPY starts late. EURUSD has a local holiday in the middle of
        # its first parent. The final XAUUSD wave is untouched.
        offset = 2 if s == "USDJPY" else 0
        lag = (index >= 610).astype(int) if s in ("EURUSD", "USDJPY") else 0
        frame["datetime"] = pd.Timestamp("2000-01-01") + pd.to_timedelta(index + lag + offset, unit="D")
        histories[s] = frame
    return histories


def calendar(data):
    return Calendar(data, dict.fromkeys(data, 1), causal_spread)


def test_union_inception_and_holidays():
    c = calendar(frames())
    assert c.opening(c.dates[0]).keys() == {"EURUSD", "XAUUSD"}
    assert c.opening(c.dates[2])["USDJPY"]["bar"] == 0
    assert "EURUSD" not in c.opening(c.dates[610])
    assert c.opening(c.dates[611])["EURUSD"]["bar"] == 610
    assert c.quality[0]["missing_inside_span"] == 1


def test_causal_imputation_and_future_mutation():
    data = frames()
    data["EURUSD"].loc[:3, "spread"] = [0, 2, 4, 0]
    before = calendar(data)
    data["EURUSD"].loc[4:, ["close", "spread"]] = 99
    after = calendar(data)
    assert [before.opening(d)["EURUSD"]["spread"] for d in before.dates[:4]] == [0, 2, 4, 3]
    for d in before.dates[:4]:
        assert before.opening(d) == after.opening(d)
        assert before.closing(d) == after.closing(d)


def test_missing_and_previous_available_fx():
    market = LastMarket()
    market.update("2020-01-02", {"EURJPY": dict(bid=130, ask=131)})
    with pytest.raises(ValueError, match="No FX"):
        market.decision("2020-01-06", {"EURJPY"})
    market.update("2020-01-03", {"USDJPY": dict(bid=110, ask=111)})
    with pytest.raises(ValueError, match="No FX"):
        market.decision("2020-01-03", {"EURJPY"})
    rates, sources, marks = market.decision("2020-01-06", {"EURJPY"})
    assert rates["EURJPY"] == 1 / 110
    assert sources["EURJPY"]["source_date"] == "2020-01-03"
    assert marks["EURJPY"]["instrument_obs_ts"].startswith("2020-01-02")


def test_duplicate_date_rejected():
    data = frames()
    data["EURUSD"].loc[1, "datetime"] = data["EURUSD"].loc[0, "datetime"]
    with pytest.raises(ValueError, match="duplicate"):
        calendar(data)


@pytest.fixture(scope="module")
def histories(tmp_path_factory):
    folder = tmp_path_factory.mktemp("historical")
    a, b = folder / "a.db", folder / "b.db"
    c = calendar(frames())
    replay(c, a)
    replay(c, b, restart=True, stop=615)
    with pytest.raises(Unverifiable):
        verify(b, RUN)
    stats = replay(c, b, restart=True, resume=True)
    return a, b, stats


def test_local_holding_and_shared_order(histories):
    a, _, _ = histories
    with closing(sqlite3.connect(a)) as conn:
        legs = conn.execute("SELECT bar,execution_ts_utc FROM fills WHERE symbol='EURUSD' AND parent_id=1 ORDER BY id").fetchall()
        assert legs[-1][0] - legs[0][0] == 20
        assert (pd.Timestamp(legs[-1][1]) - pd.Timestamp(legs[0][1])).days == 21
        assert conn.execute("SELECT action FROM orders WHERE symbol='EURUSD' AND bar=751 ORDER BY rowid").fetchall() == [
            ("exit",), ("entry",)]
        assert conn.execute("SELECT COUNT(*) FROM position_marks WHERE instrument_obs_ts < ts_utc").fetchone()[0] > 0


def test_metal_and_independent_replay(histories):
    a, b, stats = histories
    assert set(stats["checkpoints"]) == CHECKS
    for path in (a, b):
        report = verify(path, RUN)
        assert report["status"] == "PASS" and report["carried_fx_marks"] > 0
        assert report["max_error_usd"] <= 1e-6
    with closing(sqlite3.connect(a)) as conn:
        qty, mult, px, target = conn.execute(
            "SELECT f.qty,f.multiplier,f.price,p.original_allocated_usd FROM fills f JOIN parent_trades p "
            "USING(symbol,parent_id) WHERE f.symbol='XAUUSD' ORDER BY f.id LIMIT 1").fetchone()
        assert mult == 100
        assert abs(qty) * mult * px == pytest.approx(target)
    rows, diff = compare_ledgers(extract_ledger(a, RUN), extract_ledger(b, RUN))
    assert all(r["status"] == "PASS" for r in rows) and diff == 0


@pytest.mark.parametrize("sql,diagnostic", [
    ("UPDATE strategy_states SET state_json=replace(state_json, '2000-01-01', '2099-01-01') "
     "WHERE symbol='EURUSD'", "dates mismatch"),
    ("UPDATE fills SET bar=bar+1 WHERE id=1", "fills"),
    ("UPDATE position_marks SET instrument_obs_ts=ts_utc WHERE instrument_obs_ts<ts_utc", "instrument_obs_ts"),
    ("DELETE FROM daily_equity WHERE rowid=1", "daily_equity"),
    ("UPDATE session_inputs SET inputs_json='{}' WHERE bar=610", "checksum"),
    ("UPDATE fills SET multiplier=1 WHERE symbol='XAUUSD'", "multiplier"),
    ("UPDATE fills SET fx_source_ts='2099-01-01' WHERE symbol='USDJPY'", "fx_source_ts"),
])
def test_historical_corruption(histories, tmp_path, sql, diagnostic):
    path = tmp_path / "broken.db"
    with closing(sqlite3.connect(histories[0])) as src, closing(sqlite3.connect(path)) as dst:
        src.backup(dst)
        assert dst.execute(sql).rowcount > 0
        dst.commit()
    with pytest.raises(ValueError, match=diagnostic):
        verify(path, RUN)

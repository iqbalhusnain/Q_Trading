"""Decision-time missing-mark / exposure-control regressions (3C.2B.4 Part 2).

The coordinator must never silently skip a position mark, substitute an entry
price for a mark, or default non-USD conversion FX to 1.0. Incomplete
decision-time valuation hard-blocks risk-increasing allocations with a durable
incident, while valid risk-reducing liquidations remain executable.
"""
from __future__ import annotations

import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qtrading.paper.account import PortfolioAccount
from qtrading.paper.database import stage_order
from qtrading.paper.portfolio import PortfolioCoordinator, PendingAction

TS = "2021-09-03T00:01:00+00:00"
EURUSD_FX = {"source_symbol": "EURUSD", "source_date": "2021-09-02",
             "source_price": 1.1000, "direction": "inverse"}
USDJPY_FX = {"source_symbol": "USDJPY", "source_date": "2021-09-02",
             "source_price": 110.0, "direction": "inverse"}
JPY_MARK = {"mark_ts": TS, "bid": 110.0, "ask": 110.1, "quote_to_usd_rate": 1.0 / 110.0,
            "fx_source": USDJPY_FX}
EURUSD_MARK = {"bid": 1.1000, "ask": 1.1002, "quote_to_usd_rate": 1.0,
               "fx_source": {"source_symbol": "EURUSD", "source_date": "2021-09-02",
                             "source_price": 1.1000, "direction": "inverse"}}


def _mk(tmp_path, name="e.db", reopen=False):
    db = tmp_path / name
    if reopen:
        acct = PortfolioAccount.open(db, account_run_id="run1")
    else:
        acct = PortfolioAccount.create(db, environment="SYNTHETIC_TEST", account_run_id="run1", initial_equity_usd=100000.0)
    coord = PortfolioCoordinator(acct)
    for sym in ("EURUSD", "USDJPY"):
        coord.add_instrument(sym)
    return db, acct, coord


def _seed(acct, *, symbol="EURUSD", side="sell", qty=50000.0, price=1.1000, bid=1.1000, ask=1.1002,
          rate=1.0, fx_source=None, bar=0, parent_id=1, valuation_marks=None):
    oid = f"{symbol}|P{parent_id}-E"
    stage_order(acct.conn, account_run_id="run1", order_id=oid, symbol=symbol,
                side=side, qty=qty, bar=bar, parent_id=parent_id, action="entry", status="PENDING")
    res = acct.apply_fill(symbol=symbol, parent_id=parent_id, local_parent_id=parent_id,
                          order_id=oid, local_order_id=f"P{parent_id}-E", fill_id=f"F|{oid}|{bar}",
                          bar=bar, execution_ts_utc="2021-09-03T00:00:00Z", side=side, qty=qty,
                          price=price, bid=bid, ask=ask, multiplier=1.0, quote_to_usd_rate=rate,
                          fx_source=fx_source or {"source_symbol": "USD", "source_date": "2021-09-02",
                                                  "source_price": 1.0, "direction": "identity"},
                          event_identity=f"E|{oid}", is_entry=True,
                          initial_allocated_usd=abs(qty) * price * rate,
                          valuation_marks=valuation_marks or {},
                          valuation_date="2021-09-03")
    assert res["status"] == "ok", res


def _pending(coord, *, symbol="USDJPY", side="buy", bar=1, parent_id=2, bid=110.0, ask=110.1,
             price=110.1, action="entry"):
    a = PendingAction(symbol=symbol, action=action, side=side, parent_id=parent_id,
                      local_order_id=f"P{parent_id}-E", bar=bar, execution_ts_utc=TS,
                      bid=bid, ask=ask, price=price,
                      is_entry=(action == "entry"), is_exit=(action == "exit"),
                      local_parent_id=parent_id)
    coord.pending.append(a)
    return a


def _incidents(acct):
    return [dict(r) for r in acct.conn.execute("SELECT category,resolution_status FROM accounting_incidents").fetchall()]


def _fills(acct):
    return [dict(r) for r in acct.conn.execute("SELECT symbol,side,qty,price FROM fills ORDER BY rowid").fetchall()]


@pytest.mark.parametrize("bad_mark,reason", [
    (None, "missing_mark_bid_ask"),
    (EURUSD_MARK, "missing_mark_timestamp"),
    ({"bid": "abc", "ask": 1.2002}, "invalid_mark_bid_ask"),
    ({"bid": 1.2000, "ask": 1.1000}, "invalid_mark_bid_ask"),  # crossed
    ({"bid": float("nan"), "ask": 1.2002}, "invalid_mark_bid_ask"),
    ({"bid": 1.2000, "ask": 1.2002, "mark_ts": "2021-09-03T00:05:00Z"}, "future_mark_timestamp"),
    ({"bid": 1.2000, "ask": 1.2002, "mark_ts": "not-a-ts"}, "malformed_mark_timestamp"),
])
def test_invalid_or_missing_existing_mark_blocks_new_allocation(tmp_path, bad_mark, reason):
    _, acct, coord = _mk(tmp_path, f"{reason}.db")
    _seed(acct)  # existing EURUSD short 50,000 @ 1.1000
    _pending(coord)
    coord.max_mark_staleness_sec = 3600.0
    marks = {"USDJPY": JPY_MARK}
    if bad_mark is not None:
        marks["EURUSD"] = bad_mark
    res = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert len(_fills(acct)) == 1
    assert any(r.get("reason") == "incomplete_valuation" and r["detail"] == reason for r in res)
    inc = _incidents(acct)
    assert any(i["category"] == "incomplete_decision_valuation" and i["resolution_status"] == "blocked_new_allocation" for i in inc)
    # durable: survives restart
    acct.close()
    _, acct2, _ = _mk(tmp_path, f"{reason}.db", reopen=True)
    assert any(i["category"] == "incomplete_decision_valuation" for i in _incidents(acct2))
    acct2.close()


def test_stale_existing_mark_blocks_new_allocation(tmp_path):
    _, acct, coord = _mk(tmp_path, "stale_mark.db")
    _seed(acct)
    _pending(coord)
    coord.max_mark_staleness_sec = 60.0
    marks = {"USDJPY": JPY_MARK,
             "EURUSD": {"bid": 1.2000, "ask": 1.2002, "quote_to_usd_rate": 1.0,
                        "mark_ts": "2021-09-02T23:59:59Z"}}  # 61s old
    res = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert len(_fills(acct)) == 1
    assert any(r.get("reason") == "incomplete_valuation" for r in res)
    assert any(i["category"] == "incomplete_decision_valuation" for i in _incidents(acct))
    acct.close()


@pytest.mark.parametrize("mark,reason", [
    ({}, "missing_conversion_fx"),
    ({"bid": 110.0, "ask": 110.1, "quote_to_usd_rate": 1.0, "fx_source": USDJPY_FX}, "invalid_conversion_fx"),
    ({"bid": 110.0, "ask": 110.1, "quote_to_usd_rate": 1.0 / 110.0,
      "fx_source": {"source_symbol": "USDJPY", "source_date": "2021-09-04",
                    "source_price": 110.0, "direction": "inverse"}}, "invalid_or_future_fx_observation"),
    ({"bid": 110.0, "ask": 110.1, "quote_to_usd_rate": 1.0 / 110.0}, "missing_conversion_fx"),
])
def test_missing_or_invalid_non_usd_fx_never_defaults_to_one(tmp_path, mark, reason):
    _, acct, coord = _mk(tmp_path, f"fx_{reason}.db")
    # existing non-USD USDJPY long 1,000,000 JPY @ 110.0 (~$9,090.91)
    _seed(acct, symbol="USDJPY", side="buy", qty=1_000_000.0, price=110.0,
          bid=110.0, ask=110.1, rate=1.0 / 110.0, fx_source=USDJPY_FX)
    _pending(coord, symbol="EURUSD", side="buy", bid=1.2000, ask=1.2002, price=1.2002)
    res = coord.process_pending(ts_utc=TS, fx_quotes={},
                                market_marks={"USDJPY": dict(mark, mark_ts=TS),
                                              "EURUSD": {"bid": 1.2000, "ask": 1.2002, "quote_to_usd_rate": 1.0, "mark_ts": TS}},
                                fx_sources={})
    assert len(_fills(acct)) == 1
    assert any(r.get("reason") == "incomplete_valuation" for r in res)
    assert any(i["category"] == "incomplete_decision_valuation" for i in _incidents(acct))
    acct.close()


def test_unrealized_loss_reduces_capacity_and_profit_increases_it_with_complete_marks(tmp_path):
    # loss case: EURUSD short 50,000 @ 1.1000 (cash 100,000), marked at ask 1.2002:
    # unrealized = (1.1000 - 1.2002)*50000 = -5010 -> equity 94,990,
    # gross = 1.2002*50000 = 60,010, capacity 34,980 > target 94,990/28 = 3,392.50.
    _, acct, coord = _mk(tmp_path, "loss.db")
    _seed(acct)
    _pending(coord)
    marks = {"EURUSD": {"bid": 1.2000, "ask": 1.2002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
             "USDJPY": JPY_MARK}
    expected_loss_equity = 100000.0 + (1.1000 - 1.2002) * 50000.0
    res = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert res[0]["status"] == "ok"
    fills = _fills(acct)
    assert len(fills) == 2
    assert fills[1]["qty"] * 110.1 * (1.0 / 110.0) == pytest.approx(expected_loss_equity / 28.0, abs=1e-6)

    # profit case: marked at ask 1.0002 -> unrealized +4,990, equity 104,990.
    _, acct2, coord2 = _mk(tmp_path, "profit.db")
    _seed(acct2)
    _pending(coord2)
    marks2 = {"EURUSD": {"bid": 1.0000, "ask": 1.0002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
              "USDJPY": JPY_MARK}
    expected_profit_equity = 100000.0 + (1.1000 - 1.0002) * 50000.0
    res2 = coord2.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                  market_marks=marks2, fx_sources={"USDJPY": USDJPY_FX})
    assert res2[0]["status"] == "ok"
    assert _fills(acct2)[1]["qty"] * 110.1 * (1.0 / 110.0) == pytest.approx(expected_profit_equity / 28.0, abs=1e-6)
    assert _fills(acct2)[1]["qty"] > fills[1]["qty"]
    acct.close(); acct2.close()


def test_binding_1x_gross_cap_and_partial_capacity(tmp_path):
    # Existing EURUSD long 90,000 @ 1.1002, marked at bid 1.1000:
    # equity = cash + (1.1000 - 1.1002)*90000, gross = 1.1000*90000,
    # remaining capacity ~982 USD < 1/28 of equity (~3,571 USD) -> partial capacity binding.
    _, acct, coord = _mk(tmp_path, "cap.db")
    _seed(acct, side="buy", qty=90_000.0, bid=1.1000, ask=1.1002)
    cash_before = acct.cash_usd
    entry_price = acct.positions["EURUSD"].avg_entry_price
    expected_equity = cash_before + (1.1000 - entry_price) * 90_000.0
    expected_gross = 1.1000 * 90_000.0
    expected_capacity = max(0.0, expected_equity - expected_gross)
    assert 0 < expected_capacity < expected_equity / 28.0
    a = _pending(coord, symbol="USDJPY", side="buy")
    marks = {"EURUSD": {"bid": 1.1000, "ask": 1.1002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
             "USDJPY": JPY_MARK}
    res = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert res[0]["status"] == "ok"
    val = coord._valuation_state(ts_utc=TS, market_marks=marks,
                                 fx_quotes={"USDJPY": 1.0 / 110.0}, fx_sources={"USDJPY": USDJPY_FX})
    assert val["complete"]
    assert val["gross_exposure_usd"] <= 1.0 * val["equity_usd"] + 1e-6
    assert val["remaining_gross_capacity_usd"] == pytest.approx(0.0, abs=1e-4)
    assert _fills(acct)[1]["qty"] * 110.1 / 110.0 == pytest.approx(expected_capacity, abs=1e-4)

    # with zero remaining capacity another entry must be rejected by gross_exposure_cap
    _pending(coord, symbol="EURUSD", side="buy", parent_id=3, bid=1.1000, ask=1.1002, price=1.1002)
    res2 = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                 market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert any(r.get("reason") == "gross_exposure_cap" for r in res2)
    acct.close()


@pytest.mark.parametrize("bad_mark", [
    {k: v for k, v in JPY_MARK.items() if k != "mark_ts"},
    {},  # unrelated position mark is missing
    {"bid": 1.2000, "ask": 1.2002, "mark_ts": "2021-09-04T00:00:00Z"},  # future unrelated mark
])
def test_risk_reducing_liquidation_not_blocked_by_unrelated_missing_mark(tmp_path, bad_mark):
    _, acct, coord = _mk(tmp_path, "liq.db")
    _seed(acct, symbol="EURUSD", side="sell", qty=50_000.0)
    _seed(acct, symbol="USDJPY", side="buy", qty=1_000_000.0, price=110.0,
          bid=110.0, ask=110.1, rate=1.0 / 110.0, fx_source=USDJPY_FX, parent_id=2, bar=1,
          valuation_marks={"EURUSD": EURUSD_MARK})
    # exit EURUSD short (buy to close) while USDJPY mark is missing/invalid
    _pending(coord, symbol="EURUSD", side="buy", bid=1.1000, ask=1.1002, price=1.1002, action="exit")
    marks = {"EURUSD": {"bid": 1.1000, "ask": 1.1002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
             "USDJPY": bad_mark}
    res = coord.process_pending(ts_utc=TS, fx_quotes={}, market_marks=marks, fx_sources={})
    assert res[0]["status"] == "ok", res
    assert len(_fills(acct)) == 3
    assert acct.positions["EURUSD"].quantity == pytest.approx(0.0)
    assert abs(acct.positions["USDJPY"].quantity) > 0
    acct.close()


def test_simultaneous_exits_then_entries_use_post_exit_valuation(tmp_path):
    _, acct, coord = _mk(tmp_path, "simul.db")
    _seed(acct, symbol="EURUSD", side="sell", qty=50_000.0)  # short @ 1.1000
    _pending(coord, symbol="EURUSD", side="buy", bid=1.1000, ask=1.1002, price=1.1002, action="exit")
    _pending(coord, symbol="USDJPY", side="buy", bid=110.0, ask=110.1, price=110.1, parent_id=2)
    marks = {"EURUSD": {"bid": 1.1000, "ask": 1.1002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
             "USDJPY": JPY_MARK}
    res = coord.process_pending(ts_utc=TS, fx_quotes={"USDJPY": 1.0 / 110.0},
                                market_marks=marks, fx_sources={"USDJPY": USDJPY_FX})
    assert [r["status"] for r in res] == ["ok", "ok"]
    fills = _fills(acct)
    assert len(fills) == 3
    # after exit, cash = 99990 (spread 0.0002 * 50000 = -10 realized)
    # entry sized from post-exit equity snapshot / 28 = 99990/28
    assert fills[2]["qty"] * 110.1 / 110.0 == pytest.approx(99990.0 / 28.0, abs=1e-6)
    val = coord._valuation_state(ts_utc=TS, market_marks=marks,
                                 fx_quotes={"USDJPY": 1.0 / 110.0}, fx_sources={"USDJPY": USDJPY_FX})
    assert val["complete"]
    acct.close()


def test_helpers_never_fabricate_marks_or_fx(tmp_path):
    _, acct, coord = _mk(tmp_path, "helpers.db")
    _seed(acct, symbol="EURUSD", side="sell", qty=50_000.0)
    _seed(acct, symbol="USDJPY", side="buy", qty=1_000_000.0, price=110.0,
          bid=110.0, ask=110.1, rate=1.0 / 110.0, fx_source=USDJPY_FX, parent_id=2, bar=1,
          valuation_marks={"EURUSD": EURUSD_MARK})
    with pytest.raises(ValueError):
        coord._equity_snapshot(ts_utc=TS, market_marks={"EURUSD": {"bid": 1.2, "ask": 1.2002, "quote_to_usd_rate": 1.0, "mark_ts": TS}},
                               fx_quotes={"USDJPY": 1.0 / 110.0})
    with pytest.raises(ValueError):
        coord._gross_exposure_usd(market_marks={"EURUSD": {"bid": 1.2, "ask": 1.2002, "quote_to_usd_rate": 1.0, "mark_ts": TS},
                                               "_event_ts_utc": TS},
                                  fx_quotes={"USDJPY": 1.0 / 110.0})
    acct.close()


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("limit,missing,key,reason", [
    (60, {}, "mark_ts", "missing_mark_timestamp"),
    (None, {"mark_ts": None}, "instrument_obs_ts", "missing_mark_timestamp"),
    (60, {"observation_ts": "  "}, "observation_ts", "missing_mark_timestamp"),
    (60, {"mark_ts": TS, "instrument_obs_ts": "2099-01-01"}, "mark_ts", "conflicting_mark_timestamp"),
    (60, {"mark_ts": TS, "observation_ts": "bad"}, "mark_ts", "malformed_mark_timestamp"),
    (60, {"mark_ts": TS, "observation_ts": "2021-09-03T00:00:59Z"}, "mark_ts", "conflicting_mark_timestamp"),
])
def test_missing_mark_timestamp_blocks_until_retry(tmp_path, limit, missing, key, reason, restart):
    _, acct, coord = _mk(tmp_path)
    _seed(acct)
    st = coord.instruments["USDJPY"].st
    st.state, st.current_parent_id = "PENDING_ENTRY", 2
    st.pending_actions = [dict(action="entry", due_bar=1, parent_id=2, side="long",
                               signal_direction=-1, signal_bar=0, reason="fresh_signal")]
    bar = dict(bar=1, bid=110.0, ask=110.1, ts_utc=TS, quote_ts_utc=TS)
    coord.max_mark_staleness_sec = limit
    marks = {"EURUSD": dict(EURUSD_MARK, **missing), "USDJPY": JPY_MARK}
    kwargs = dict(ts_utc=TS, market_marks=marks, fx_quotes={"USDJPY": 1 / 110},
                  fx_sources={"USDJPY": USDJPY_FX})
    assert coord.on_open("USDJPY", bar)["actions"] == ["entry"]
    result = coord.process_pending(**kwargs)
    assert len(_fills(acct)) == 1
    assert result[0]["detail"] == reason
    if restart:
        acct.close()
        _, acct, coord = _mk(tmp_path, reopen=True)
        coord.restore()
        coord.max_mark_staleness_sec = limit
    assert any(i["category"] == "incomplete_decision_valuation" for i in _incidents(acct))
    marks["EURUSD"] = dict(EURUSD_MARK, **{key: "2021-09-03T05:00:00+05:00"})
    if reason == "conflicting_mark_timestamp":
        marks["EURUSD"]["instrument_obs_ts"] = "2021-09-03T00:00:00Z"
    assert coord.on_open("USDJPY", bar)["actions"] == ["entry"]
    assert coord.on_open("USDJPY", bar)["status"] == "duplicate"
    assert coord.process_pending(**kwargs)[0]["status"] == "ok"
    assert coord.on_open("USDJPY", bar)["actions"] == []
    coord.process_pending(**kwargs)
    assert len(_fills(acct)) == 2
    assert coord.instruments["USDJPY"].st.scheduled_exit_bar == 21
    acct.close()
    _, acct, coord = _mk(tmp_path, reopen=True)
    coord.restore()
    assert coord.on_open("USDJPY", bar)["actions"] == []
    coord.process_pending(**kwargs)
    assert len(_fills(acct)) == 2
    acct.close()


@pytest.mark.parametrize("table,field", [
    ("fills", "order_id"), ("fills", "fill_id"), ("fills", "execution_ts_utc"),
    ("orders", "order_id"), ("orders", "confirmed_fill_id"), ("orders", "execution_ts_utc"),
])
def test_restart_detects_sqlite_corruption(tmp_path, table, field):
    import sqlite3
    from scripts.demo_paper_portfolio import compare_ledgers, extract_ledger

    db, acct, _ = _mk(tmp_path)
    _seed(acct)
    acct.close()
    baseline = extract_ledger(db)
    assert compare_ledgers(baseline, extract_ledger(db))[0][0]["status"] == "PASS"
    with sqlite3.connect(db) as conn:
        assert conn.execute(f"UPDATE {table} SET {field} = ?", ("corrupt",)).rowcount == 1
    conn.close()
    rows, diff = compare_ledgers(baseline, extract_ledger(db))
    assert diff == 0
    assert any(r["section"] == table and r["field"] == field and r["status"] == "FAIL"
               for r in rows), rows

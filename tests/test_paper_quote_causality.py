"""Execution-time quote causality regressions (3C.2B.4 Part 1).

Quote observation timestamp is validated against the actual execution event
timestamp, never against wall-clock time. Missing/malformed/future/stale quotes
are rejected with durable incidents, pending canonical actions are preserved,
and a subsequent valid quote executes exactly once.
"""
from __future__ import annotations

import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from qtrading.paper.account import PortfolioAccount
from qtrading.paper.portfolio import PortfolioCoordinator


EXEC_TS = "2021-09-03T00:00:00Z"
FUTURE_DAY = "2021-09-04T00:00:00Z"


def _mk(tmp_path, name="q.db"):
    db = tmp_path / name
    acct = PortfolioAccount.create(db, environment="SYNTHETIC_TEST", account_run_id="run1", initial_equity_usd=100000.0)
    coord = PortfolioCoordinator(acct)
    coord.add_instrument("EURUSD")
    return db, acct, coord


def _seed_entry(coord, *, side="short", due_bar=1, parent_id=1):
    st = coord.instruments["EURUSD"].st
    st.state = "PENDING_ENTRY"
    st.current_parent_id = parent_id
    st.original_signal_direction = 1 if side == "short" else -1
    st.original_signal_bar = due_bar - 1
    st.scheduled_exit_bar = due_bar + 20
    st.pending_actions = [{
        "action": "entry", "reason": "fresh_signal", "due_bar": due_bar, "side": side,
        "parent_id": parent_id, "signal_bar": due_bar - 1, "signal_direction": st.original_signal_direction,
        "signal_z": 2.3 if side == "short" else -2.3, "er_t": 2, "vol_t": 2,
        "order_id": f"EURUSD|P{parent_id}-E",
    }]


def _marks(bid=1.1000, ask=1.1002):
    return {"EURUSD": {"bid": bid, "ask": ask, "quote_to_usd_rate": 1.0}}


def _fill_rows(acct):
    return [dict(r) for r in acct.conn.execute(
        "SELECT side,qty,price,bar,execution_ts_utc,parent_id,local_order_id FROM fills ORDER BY rowid").fetchall()]


def _incident_categories(acct):
    return [r["category"] for r in acct.conn.execute("SELECT category FROM accounting_incidents").fetchall()]


def _attempt(coord, acct, *, quote_ts=FUTURE_DAY, event_ts=EXEC_TS, bar=1):
    qbar = {"bar": bar, "open": 1.1000, "bid": 1.1000, "ask": 1.1002,
            "ts_utc": event_ts, "quote_ts_utc": quote_ts}
    out = coord.on_open("EURUSD", qbar)
    res = coord.process_pending(ts_utc=event_ts, market_marks=_marks())
    return out, res


@pytest.mark.parametrize("quote_ts,reason", [
    (FUTURE_DAY, "future_quote_timestamp"),                 # 2021-09-04 quote for 2021-09-03 exec
    ("2021-09-03T00:00:01Z", "future_quote_timestamp"),     # one second ahead
    (None, "missing_quote_timestamp"),                      # missing quote timestamp
    ("not-a-timestamp", "malformed_quote_timestamp"),       # malformed
    ("2021-09-03 00:00:00", "malformed_quote_timestamp"),   # naive/ambiguous timezone
])
def test_rejected_quotes_preserve_pending_and_execute_once_on_valid_retry(tmp_path, quote_ts, reason):
    _, acct, coord = _mk(tmp_path, f"{reason}.db")
    _seed_entry(coord)
    out, res = _attempt(coord, acct, quote_ts=quote_ts)
    assert out["actions"] == []
    assert out["reason"] == reason
    assert not any(r.get("status") == "ok" for r in res)
    assert _fill_rows(acct) == []
    assert acct.cash_usd == pytest.approx(100000.0)
    assert acct.positions.get("EURUSD") is None
    # canonical pending action preserved
    assert len(coord.instruments["EURUSD"].st.pending_actions) == 1
    assert reason in _incident_categories(acct)

    # subsequent valid quote executes exactly once
    out2, res2 = _attempt(coord, acct, quote_ts=EXEC_TS)
    assert out2["actions"] == ["entry"]
    assert sum(1 for r in res2 if r.get("status") == "ok") == 1
    fills = _fill_rows(acct)
    assert len(fills) == 1
    assert fills[0]["side"] == "sell" and fills[0]["price"] == pytest.approx(1.1000)
    assert fills[0]["execution_ts_utc"].startswith("2021-09-03T00:00:00")

    # duplicate delivery must not double-fill
    out3, res3 = _attempt(coord, acct, quote_ts=EXEC_TS)
    assert len(_fill_rows(acct)) == 1
    acct.close()


def test_equivalent_timzones_and_identical_timestamps_accepted(tmp_path):
    _, acct, coord = _mk(tmp_path, "tz.db")
    _seed_entry(coord)
    # 2021-09-03T02:00:00+02:00 == 2021-09-03T00:00:00Z
    out, res = _attempt(coord, acct, quote_ts="2021-09-03T02:00:00+02:00")
    assert out["actions"] == ["entry"]
    assert sum(1 for r in res if r.get("status") == "ok") == 1
    assert len(_fill_rows(acct)) == 1
    assert "future_quote_timestamp" not in _incident_categories(acct)
    acct.close()

    _, acct2, coord2 = _mk(tmp_path, "same.db")
    _seed_entry(coord2)
    out2, res2 = _attempt(coord2, acct2, quote_ts=EXEC_TS)
    assert out2["actions"] == ["entry"]
    assert sum(1 for r in res2 if r.get("status") == "ok") == 1
    assert len(_fill_rows(acct2)) == 1
    acct2.close()


def test_stale_quote_under_configured_policy(tmp_path):
    _, acct, coord = _mk(tmp_path, "stale.db")
    coord.max_quote_staleness_sec = 60.0
    _seed_entry(coord)
    # 59s old -> valid
    out, res = _attempt(coord, acct, quote_ts="2021-09-02T23:59:01Z")
    assert out["actions"] == ["entry"]
    assert len(_fill_rows(acct)) == 1
    # 61s old -> rejected
    _, acct2, coord2 = _mk(tmp_path, "stale2.db")
    coord2.max_quote_staleness_sec = 60.0
    _seed_entry(coord2)
    out2, res2 = _attempt(coord2, acct2, quote_ts="2021-09-02T23:58:59Z")
    assert out2["reason"] == "stale_quote" and out2["actions"] == []
    assert _fill_rows(acct2) == []
    assert "stale_quote" in _incident_categories(acct2)
    assert len(coord2.instruments["EURUSD"].st.pending_actions) == 1
    acct.close(); acct2.close()


def test_historical_replay_independent_of_wall_clock(tmp_path, monkeypatch):
    import qtrading.paper.database as dbmod
    import qtrading.paper.portfolio as pmod

    def run_with_clock(name, clock):
        monkeypatch.setattr(dbmod, "utc_now", lambda: clock)
        monkeypatch.setattr(pmod, "utc_now", lambda: clock)
        _, acct, coord = _mk(tmp_path, f"{name}.db")
        _seed_entry(coord)
        _attempt(coord, acct, quote_ts="2021-09-03T00:00:00Z")
        rows = _fill_rows(acct)
        inc = _incident_categories(acct)
        cash = acct.cash_usd
        acct.close()
        return rows, inc, cash

    a = run_with_clock("clock_2021", "2021-09-03T12:00:00+00:00")
    b = run_with_clock("clock_2035", "2035-06-15T00:00:00+00:00")
    assert a == b
    assert len(a[0]) == 1 and a[1] == []


def test_flip_close_flip_open_and_scheduled_exit_paths(tmp_path):
    _, acct, coord = _mk(tmp_path, "lifecycle.db")
    # open a short reversal position first via the accounting interface
    from qtrading.paper.database import stage_order
    stage_order(acct.conn, account_run_id="run1", order_id="EURUSD|P1-E", symbol="EURUSD",
                side="sell", qty=1000.0, bar=0, parent_id=1, action="entry", status="PENDING")
    acct.apply_fill(symbol="EURUSD", parent_id=1, local_parent_id=1, order_id="EURUSD|P1-E",
                    local_order_id="P1-E", fill_id="F|EURUSD|P1-E|0", bar=0,
                    execution_ts_utc="2021-09-02T00:00:00Z", side="sell", qty=1000.0,
                    price=1.1000, bid=1.1000, ask=1.1002, multiplier=1.0, quote_to_usd_rate=1.0,
                    fx_source={"source_symbol": "USD", "source_date": "2021-09-02", "source_price": 1.0, "direction": "identity"},
                    event_identity="E|EURUSD|P1-E", is_entry=True, initial_allocated_usd=1100.0)
    st = coord.instruments["EURUSD"].st
    st.state = "PENDING_FLIP"
    st.position_side = "short"
    st.position_qty = -1000.0
    st.current_parent_id = 1
    st.original_signal_direction = -1
    st.original_signal_bar = 0
    st.scheduled_exit_bar = 21
    st.flip_decision_bar = 0
    st.pending_actions = [{
        "action": "flip", "reason": "qualifying_repeat", "due_bar": 1, "side": "long",
        "parent_id": 1, "signal_bar": 0, "order_id": "EURUSD|P1-X",
    }]
    # future quote: neither flip_close nor flip_open may confirm
    out, res = _attempt(coord, acct, quote_ts=FUTURE_DAY)
    assert out["actions"] == [] and out["reason"] == "future_quote_timestamp"
    assert len(_fill_rows(acct)) == 1  # only the seed fill
    assert len(st.pending_actions) == 1 and st.state == "PENDING_FLIP"
    assert "future_quote_timestamp" in _incident_categories(acct)

    # valid quote: flip_close (buy) then flip_open (buy momentum) at same open
    out2, res2 = _attempt(coord, acct, quote_ts=EXEC_TS)
    assert out2["actions"] == ["flip"]
    fills = _fill_rows(acct)
    assert len(fills) == 3
    assert [f["side"] for f in fills[1:]] == ["buy", "buy"]
    assert [f["local_order_id"] for f in fills[1:]] == ["P1-FC", "P1-MO"]
    assert fills[1]["price"] == pytest.approx(1.1002)  # buy to close short at ask
    assert fills[2]["price"] == pytest.approx(1.1002)  # buy momentum at ask
    assert st.state == "MOMENTUM"

    # scheduled exit at bar 21 with future quote -> position & state preserved
    qbar = {"bar": 21, "open": 1.1200, "bid": 1.1200, "ask": 1.1202,
            "ts_utc": "2021-09-23T00:00:00Z", "quote_ts_utc": "2021-09-24T00:00:00Z"}
    out3 = coord.on_open("EURUSD", qbar)
    res3 = coord.process_pending(ts_utc="2021-09-23T00:00:00Z", market_marks=_marks(1.1200, 1.1202))
    assert out3["reason"] == "future_quote_timestamp" and out3["actions"] == []
    assert len(_fill_rows(acct)) == 3
    assert st.state == "MOMENTUM"
    assert acct.positions["EURUSD"].quantity > 0

    # valid exit quote -> exactly one exit fill
    qbar2 = {**qbar, "quote_ts_utc": "2021-09-23T00:00:00Z"}
    out4 = coord.on_open("EURUSD", qbar2)
    res4 = coord.process_pending(ts_utc="2021-09-23T00:00:00Z", market_marks=_marks(1.1200, 1.1202))
    assert out4["actions"] == ["exit"]
    assert len(_fill_rows(acct)) == 4
    assert _fill_rows(acct)[-1]["side"] == "sell"
    assert acct.positions["EURUSD"].quantity == pytest.approx(0.0)
    acct.close()

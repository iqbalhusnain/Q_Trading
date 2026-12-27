"""Black-box corruption tests. The original databases are never modified."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from scripts.demo_paper_portfolio import compare_ledgers, extract_ledger

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts/check_paper_account.py"


@pytest.fixture(scope="module")
def databases(tmp_path_factory):
    # Reuse the two outputs of the current acceptance run when explicitly provided.
    if os.environ.get("PAPER_VERIFIER_DB_DIR"):
        work = Path(os.environ["PAPER_VERIFIER_DB_DIR"])
    else:
        work = tmp_path_factory.mktemp("sessions")
        subprocess.run([sys.executable, str(ROOT / "scripts/demo_paper_portfolio.py"),
                        "--work-dir", str(work), "--output-dir", str(work / "reports")], check=True)
    return work / "uninterrupted.db", work / "restart.db"


def invoke(db, run="run1"):
    result = subprocess.run([sys.executable, str(CHECK), "--db", str(db), "--account-run-id", run],
                            capture_output=True, text=True)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


def test_clean_and_restart(databases):
    results = []
    for db in databases:
        code, result = invoke(db)
        assert code == 0 and result["status"] == "PASS", result
        assert result["initial_equity_usd"] == 100000
        assert result["ending_equity_usd"] == 98493.38390037818
        assert result["max_error_usd"] <= 1e-6
        assert result["max_daily_equity_error_usd"] == 0
        assert [result[k] for k in ("instruments", "completed_parents", "fills", "daily_valuations",
                                    "position_marks", "open_positions")] == [5, 12, 26, 860, 240, 0]
        results.append(result)
    assert results[0] == results[1]
    rows, diff = compare_ledgers(*map(extract_ledger, databases))
    assert diff == 0 and all(r["status"] == "PASS" for r in rows), rows[:1]


def test_missing_database_is_not_created(tmp_path):
    db = tmp_path / "absent.db"
    assert invoke(db)[0] != 0
    assert not db.exists()


def test_account_scope_and_legacy_migration(databases, tmp_path):
    src = databases[0]
    assert invoke(src, "unknown")[0] != 0
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as conn:
        with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old:
            old.backup(conn)
        conn.execute("DROP TABLE session_inputs")
        conn.execute("DELETE FROM schema_migrations WHERE version=4")
        conn.commit()
        assert invoke(path)[0] == 2
        from qtrading.paper.database import apply_migrations
        conn.row_factory = sqlite3.Row
        assert apply_migrations(conn) == apply_migrations(conn) == 4
        assert conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 26
    code, report = invoke(path)
    assert code == 2 and report["status"] == "UNVERIFIABLE"


TABLES = ("account_runs", "account_config", "instruments", "strategy_states", "orders", "fills",
          "cash_ledger", "processed_events", "positions", "parent_trades", "daily_equity",
          "position_marks", "accounting_incidents", "session_inputs")


def mutations(src):
    for table in TABLES:
        first = f" WHERE rowid=(SELECT min(rowid) FROM {table})"
        yield table + ".delete_one", f"DELETE FROM {table}" + first, ()
        yield table + ".delete_all", f"DELETE FROM {table}", ()
        for _, field, kind, *_ in src.execute(f"PRAGMA table_info({table})"):
            if field in {"id", "account_run_id", "updated_at_utc", "confirmed_at_utc"}:
                continue
            if field == "created_at_utc" and table != "daily_equity":
                continue
            if table == "account_runs" and field != "initial_equity_usd":
                continue
            if field.endswith("_json") and table != "session_inputs":
                row = src.execute(f"SELECT {field} FROM {table} ORDER BY rowid LIMIT 1").fetchone()
                if row[0]:
                    obj = json.loads(row[0])
                    paths = list(obj)
                    if table == "strategy_states":
                        paths = ["state." + k for k in ("position_qty", "current_parent_id", "position_side",
                                 "scheduled_exit_bar", "state", "actual_entry_price", "last_fill_price",
                                 "last_fill_bar", "pending_actions", "last_processed_completed_bar",
                                 "processed_event_ids", "original_signal_bar", "original_signal_timestamp",
                                 "original_signal_direction", "last_processed_event_id")]
                    if table in ("fills", "cash_ledger", "position_marks"):
                        paths += [f"{k}.{child}" for k in obj if isinstance(obj[k], dict) for child in obj[k]]
                    for key in paths:
                        yield f"{table}.{field}.{key}", (
                            f"UPDATE {table} SET {field}=json_set({field}, '$.{key}', 'altered')" + first), ()
                    continue
            value = "123456.125" if kind in ("REAL", "INTEGER") else "'altered'"
            if field in ("side", "status") and table == "orders":
                value = "'buy'" if field == "side" else "'CANCELLED'"
            if field == "side" and table == "fills":
                value = "'buy'"
            if field == "active":
                value = "0"
            yield f"{table}.{field}", f"UPDATE {table} SET {field}={value}" + first, ()
    for field in ("momentum_qty", "momentum_pnl_usd", "realized_reversal_pnl_usd", "flip_execution_bar"):
        yield "parent_trades.flip." + field, f"UPDATE parent_trades SET {field}=0 WHERE flip_execution_bar IS NOT NULL", ()
    for name, value in (("nan", float("nan")), ("infinity", float("inf")), ("null", None)):
        yield "fills." + name, "UPDATE fills SET fx_source_price=? WHERE id=1", (value,)
    yield "fills.wrong_direction", "UPDATE fills SET fx_direction='direct' WHERE id=1", ()
    yield "fills.future", "UPDATE fills SET execution_ts_utc='2099-01-01T00:00:00Z' WHERE id=1", ()
    yield "processed_events.duplicate", (
        "INSERT INTO processed_events SELECT account_run_id,event_identity||'copy',event_type,"
        "symbol,payload_json,created_at_utc FROM processed_events LIMIT 1"), ()
    yield "cash_ledger.fabricated", "UPDATE cash_ledger SET amount_usd=999 WHERE id=2", ()
    yield "orders.broken_parent", "UPDATE orders SET parent_id=999 WHERE rowid=1", ()
    yield "fills.conflicting_event", (
        "UPDATE fills SET event_identity=(SELECT event_identity FROM fills WHERE id=1) WHERE id=2"), ()
    yield "position_marks.duplicate", (
        "INSERT INTO position_marks(account_run_id,symbol,ts_utc,bid,ask,mark_price,unrealized_pnl_usd,"
        "payload_json) SELECT account_run_id,symbol,ts_utc,bid,ask,mark_price,unrealized_pnl_usd,"
        "payload_json FROM position_marks LIMIT 1"), ()


    # Recompute the audit checksum so these cases also exercise economic and time checks.
    original = src.execute("SELECT inputs_json FROM session_inputs WHERE bar=601").fetchone()[0]
    for path, value in [
        ("opens.EURCHF.quote_ts_utc", "2099-01-01T00:00:00Z"),
        ("opens.EURCHF.ask", 0.1),
        ("opens.EURCHF.bid", 0.92),
        ("decision_marks.USDJPY.mark_ts", "2099-01-01T00:00:00Z"),
        ("fx_sources.USDJPY.source_date", "2099-01-01"),
        ("fx_sources.USDJPY.direction", "direct"),
        ("fx_sources.EURCHF.source_price", 0.5),
        ("intents", []),
    ]:
        record = json.loads(original)
        current = record
        *parents, leaf = path.split(".")
        for key in parents:
            current = current[key]
        current[leaf] = value
        raw = json.dumps(record, sort_keys=True)
        yield "session_inputs." + path, (
            "UPDATE session_inputs SET inputs_json=?, checksum=? WHERE bar=601"), (
            raw, hashlib.sha256(raw.encode()).hexdigest())


def test_corruption_matrix(databases, tmp_path):
    baseline = extract_ledger(databases[0])
    results = []
    with closing(sqlite3.connect(databases[0].as_uri() + "?mode=ro", uri=True)) as src:
        for index, (name, sql, params) in enumerate(mutations(src)):
            path = tmp_path / f"case{index}.db"
            with closing(sqlite3.connect(path)) as copy:
                src.backup(copy)
                copy.execute("PRAGMA foreign_keys=OFF")
                copy.execute("PRAGMA ignore_check_constraints=ON")
                assert copy.execute(sql, params).rowcount > 0, name
                copy.commit()
            code, report = invoke(path)
            detail = report.get("diagnostic", "")
            detected = (code in (1, 2) and bool(detail.strip()) and
                        report["status"] in ("FAIL", "UNVERIFIABLE") and
                        any(word in detail for word in (*TABLES, "quote timestamp", "bid/ask",
                            "decision_marks", "fx_sources", "missing", "parent", "integrity_check")))
            if name in ("positions.delete_all", "cash_ledger.delete_all", "processed_events.delete_all",
                        "fills.fx_source_price"):
                rows, _ = compare_ledgers(baseline, extract_ledger(path))
                detected &= any(r["status"] == "FAIL" and r["section"] == name.split(".")[0] for r in rows)
            results.append(dict(case=name, exit_code=code, diagnostic=detail,
                                status="PASS" if detected else "FAIL"))
            path.unlink()
    if os.environ.get("PAPER_CORRUPTION_CSV"):
        with Path(os.environ["PAPER_CORRUPTION_CSV"]).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=results[0])
            writer.writeheader()
            writer.writerows(results)
    assert len({r["case"] for r in results}) == len(results)
    assert not [r for r in results if r["status"] != "PASS"], [r for r in results if r["status"] != "PASS"]

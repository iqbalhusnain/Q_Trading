"""SQLite foundation for paper-trading persistence (3C.1).

Scope (3C.1 only): schema/migrations, isolation, durable fill/order/incident persistence primitives.
No portfolio P&L calculations, no MT5, no broker submission.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .migrations import MIGRATIONS, SCHEMA_VERSION

ENVIRONMENTS = {"SYNTHETIC_TEST", "HISTORICAL_REPLAY", "PROSPECTIVE_PAPER"}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level=None, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    # WAL/sync only meaningful for file DBs; safe to set.
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=FULL;")
    return conn


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def _validate_environment(environment: str) -> str:
    env = str(environment).upper()
    if env not in ENVIRONMENTS:
        raise ValueError(f"invalid environment: {environment}")
    return env


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK;")
        raise
    else:
        conn.execute("COMMIT;")


def _exec_script(conn: sqlite3.Connection, sql: str) -> None:
    # Execute script statements inside an existing transaction (executescript() would auto-commit).
    for stmt in sql.split(';'):
        s = stmt.strip()
        if s:
            conn.execute(s)


def apply_migrations(conn: sqlite3.Connection) -> int:
    conn.execute("PRAGMA foreign_keys=ON;")
    # schema_migrations table creation itself must be atomic/simple
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at_utc TEXT NOT NULL)"
    )
    row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    current = int(row["v"] or 0)
    for version, name, sql in MIGRATIONS:
        if version <= current:
            continue
        if version != current + 1:
            raise RuntimeError(f"migration gap: current={current} next={version}")
        try:
            with transaction(conn):
                _exec_script(conn, sql)
                conn.execute(
                    "INSERT INTO schema_migrations(version,name,applied_at_utc) VALUES (?,?,?)",
                    (version, name, utc_now()),
                )
        except Exception:
            raise
        current = version
    return get_schema_version(conn)


def get_schema_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row["v"] or 0)


def integrity_check(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("PRAGMA integrity_check;").fetchall()
    return [str(r[0]) for r in rows]


def open_database(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    conn = _connect(p)
    # Ensure FK enforcement is active for this connection.
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def close_database(conn: sqlite3.Connection) -> None:
    conn.close()


def initialize_database(path: str | Path, environment: str) -> sqlite3.Connection:
    p = Path(path)
    _ensure_parent(p)
    env = _validate_environment(environment)
    conn = _connect(p)
    apply_migrations(conn)
    # environment isolation / db metadata
    row = conn.execute("SELECT key, value FROM db_metadata WHERE key IN ('environment','created_at_utc')").fetchall()
    meta = {r["key"]: r["value"] for r in row}
    if "environment" in meta:
        if meta["environment"] != env:
            close_database(conn)
            raise ValueError(f"database environment mismatch: existing={meta['environment']} requested={env}")
    else:
        with transaction(conn):
            conn.execute("INSERT OR REPLACE INTO db_metadata(key,value) VALUES ('environment',?)", (env,))
            conn.execute("INSERT OR REPLACE INTO db_metadata(key,value) VALUES ('created_at_utc',?)", (utc_now(),))
            conn.execute("INSERT OR REPLACE INTO db_metadata(key,value) VALUES ('schema_version',?)", (str(SCHEMA_VERSION),))
    # keep schema_version metadata updated
    conn.execute("INSERT OR REPLACE INTO db_metadata(key,value) VALUES ('schema_version',?)", (str(get_schema_version(conn)),))
    return conn


def register_account_run(conn: sqlite3.Connection, *, account_run_id: str, environment: str, strategy_version: str = "",
                         research_protocol_version: str = "", initial_equity_usd: float = 100000.0) -> None:
    env = _validate_environment(environment)
    db_env = conn.execute("SELECT value FROM db_metadata WHERE key='environment'").fetchone()
    if db_env is None or db_env["value"] != env:
        raise ValueError("environment mismatch")
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO account_runs(account_run_id, environment, strategy_version, research_protocol_version,
                                     initial_equity_usd, created_at_utc, status)
            VALUES (?,?,?,?,?,?,?)
            """,
            (account_run_id, env, strategy_version, research_protocol_version, float(initial_equity_usd), utc_now(), "CREATED"),
        )


def acquire_writer_lock(conn: sqlite3.Connection, *, account_run_id: str, owner: str, ttl_seconds: int = 300) -> None:
    now = utc_now()
    with transaction(conn):
        row = conn.execute("SELECT owner, heartbeat_utc FROM writer_locks WHERE account_run_id=?", (account_run_id,)).fetchone()
        if row is not None:
            # stale lock recovery allowed if ttl expired
            hb = row["heartbeat_utc"]
            try:
                hb_dt = datetime.fromisoformat(hb.replace("Z", "+00:00"))
                age = (datetime.now(timezone.utc) - hb_dt).total_seconds()
            except Exception:
                age = ttl_seconds + 1
            if age <= ttl_seconds and row["owner"] != owner:
                raise RuntimeError(f"writer lock active for account_run_id={account_run_id}")
            conn.execute("DELETE FROM writer_locks WHERE account_run_id=?", (account_run_id,))
        conn.execute(
            "INSERT INTO writer_locks(account_run_id, owner, acquired_at_utc, heartbeat_utc) VALUES (?,?,?,?)",
            (account_run_id, owner, now, now),
        )


def refresh_writer_lock(conn: sqlite3.Connection, *, account_run_id: str, owner: str) -> None:
    with transaction(conn):
        row = conn.execute("SELECT owner FROM writer_locks WHERE account_run_id=?", (account_run_id,)).fetchone()
        if row is None or row["owner"] != owner:
            raise RuntimeError("writer lock not owned")
        conn.execute("UPDATE writer_locks SET heartbeat_utc=? WHERE account_run_id=? AND owner=?", (utc_now(), account_run_id, owner))


def release_writer_lock(conn: sqlite3.Connection, *, account_run_id: str, owner: str) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM writer_locks WHERE account_run_id=? AND owner=?", (account_run_id, owner))


def recover_stale_writer_lock(conn: sqlite3.Connection, *, account_run_id: str, ttl_seconds: int = 300) -> bool:
    row = conn.execute("SELECT heartbeat_utc FROM writer_locks WHERE account_run_id=?", (account_run_id,)).fetchone()
    if row is None:
        return True
    try:
        hb_dt = datetime.fromisoformat(row["heartbeat_utc"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - hb_dt).total_seconds()
    except Exception:
        age = ttl_seconds + 1
    if age <= ttl_seconds:
        return False
    with transaction(conn):
        conn.execute("DELETE FROM writer_locks WHERE account_run_id=?", (account_run_id,))
    return True


# ---------- minimal durable persistence primitives (3C.1) ----------

def record_processed_event(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str, event_type: str,
                           symbol: str | None = None, payload: dict[str, Any] | None = None) -> bool:
    """Returns True if inserted, False if duplicate."""
    try:
        with transaction(conn):
            conn.execute(
                """INSERT INTO processed_events(account_run_id,event_identity,event_type,symbol,payload_json,created_at_utc)
                   VALUES (?,?,?,?,?,?)""",
                (account_run_id, event_identity, event_type, symbol, json.dumps(payload or {}, sort_keys=True), utc_now()),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def stage_order(conn: sqlite3.Connection, *, account_run_id: str, order_id: str, symbol: str, side: str, qty: float,
                bar: int | None, parent_id: int | None, action: str, status: str = "PENDING") -> None:
    if not (isinstance(qty, (int, float)) and float(qty) > 0 and float(qty) == float(qty) and abs(float(qty)) != float('inf')):
        raise ValueError("invalid qty")
    if side not in ("buy", "sell"):
        raise ValueError("invalid side")
    with transaction(conn):
        conn.execute(
            """INSERT INTO orders(account_run_id,order_id,symbol,side,qty,bar,parent_id,action,status,created_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (account_run_id, order_id, symbol, side, float(qty), bar, parent_id, action, status, utc_now()),
        )


def _validate_financial(value: Any, *, positive: bool = False) -> float:
    v = float(value)
    if not (v == v and abs(v) != float('inf')):  # finite
        raise ValueError("nonfinite financial value")
    if positive and v <= 0:
        raise ValueError("nonpositive financial value")
    return v


def record_fill(conn: sqlite3.Connection, *, account_run_id: str, symbol: str, parent_id: int | None, order_id: str,
                fill_id: str, bar: int | None, side: str, qty: float, price: float, event_identity: str | None = None,
                payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Durably record a confirmed fill. Idempotent on identical identity+payload; rejects conflicts and invalid cases."""
    qty_v = _validate_financial(qty)
    if qty_v == 0:
        raise ValueError("zero qty")
    price_v = _validate_financial(price, positive=True)
    if side not in ("buy", "sell"):
        raise ValueError("invalid side")
    identity = f"{account_run_id}|{symbol}|{parent_id}|{order_id}|{fill_id}"
    payload_json = json.dumps(payload or {"bar": bar, "side": side, "qty": qty_v, "price": price_v}, sort_keys=True)
    with transaction(conn):
        # ensure account exists
        ar = conn.execute("SELECT account_run_id FROM account_runs WHERE account_run_id=?", (account_run_id,)).fetchone()
        if ar is None:
            raise ValueError("unknown account_run_id")
        order = conn.execute("SELECT * FROM orders WHERE account_run_id=? AND order_id=?", (account_run_id, order_id)).fetchone()
        if order is None:
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="unknown_order_id",
                             expected=None, received={"payload": json.loads(payload_json)}, resolution_status="rejected")
            return {"status": "rejected", "reason": "unknown_order_id"}
        if order["status"] == "REJECTED":
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="rejected_order_cannot_accept_fill",
                             expected={"status": "PENDING"}, received={"status": order["status"], "payload": json.loads(payload_json)},
                             resolution_status="rejected")
            return {"status": "rejected", "reason": "rejected_order_cannot_accept_fill"}
        if order["status"] == "CONFIRMED":
            # same order cannot receive second financial fill (full-fill-only model)
            existing = conn.execute("SELECT * FROM fills WHERE account_run_id=? AND order_id=?", (account_run_id, order_id)).fetchone()
            if existing is not None and existing["fill_id"] == fill_id:
                # identical identity - check payload
                existing_payload = json.loads(existing["payload_json"])
                new_payload = json.loads(payload_json)
                if existing_payload != new_payload:
                    _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                                     order_id=order_id, fill_id=fill_id, category="conflicting_fill_identity",
                                     expected=existing_payload, received=new_payload, resolution_status="rejected")
                    return {"status": "rejected", "reason": "conflicting_fill_identity"}
                return {"status": "duplicate"}
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="completed_order_new_fill",
                             expected={"order_id": order_id, "existing_fill_id": existing["fill_id"] if existing else None},
                             received=json.loads(payload_json), resolution_status="rejected")
            return {"status": "rejected", "reason": "completed_order_new_fill"}
        # validate against order
        if str(order["symbol"]) != str(symbol):
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="symbol_mismatch",
                             expected={"symbol": order["symbol"]}, received={"symbol": symbol}, resolution_status="rejected")
            return {"status": "rejected", "reason": "symbol_mismatch"}
        if str(order["side"]) != str(side):
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="direction_mismatch",
                             expected={"side": order["side"]}, received={"side": side}, resolution_status="rejected")
            return {"status": "rejected", "reason": "direction_mismatch"}
        if abs(abs(qty_v) - abs(float(order["qty"]))) > 1e-9:
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="quantity_mismatch",
                             expected={"qty": float(order["qty"])}, received={"qty": qty_v}, resolution_status="rejected")
            return {"status": "rejected", "reason": "quantity_mismatch"}
        if order["parent_id"] is not None and parent_id is not None and int(order["parent_id"]) != int(parent_id):
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="parent_mismatch",
                             expected={"parent_id": order["parent_id"]}, received={"parent_id": parent_id}, resolution_status="rejected")
            return {"status": "rejected", "reason": "parent_mismatch"}
        # existing identity?
        existing = conn.execute(
            "SELECT * FROM fills WHERE account_run_id=? AND symbol=? AND parent_id IS ? AND order_id=? AND fill_id=?",
            (account_run_id, symbol, parent_id, order_id, fill_id),
        ).fetchone()
        if existing is not None:
            existing_payload = json.loads(existing["payload_json"])
            new_payload = json.loads(payload_json)
            if existing_payload != new_payload:
                _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                                 order_id=order_id, fill_id=fill_id, category="conflicting_fill_identity",
                                 expected=existing_payload, received=new_payload, resolution_status="rejected")
                return {"status": "rejected", "reason": "conflicting_fill_identity"}
            return {"status": "duplicate"}
        # one confirmed fill per order (full fill only)
        existing_for_order = conn.execute("SELECT fill_id FROM fills WHERE account_run_id=? AND order_id=?", (account_run_id, order_id)).fetchone()
        if existing_for_order is not None:
            _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category="completed_order_new_fill",
                             expected={"existing_fill_id": existing_for_order["fill_id"]}, received=json.loads(payload_json),
                             resolution_status="rejected")
            return {"status": "rejected", "reason": "completed_order_new_fill"}

        conn.execute(
            """INSERT INTO fills(account_run_id,symbol,parent_id,order_id,fill_id,bar,side,qty,price,event_identity,payload_json,created_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_run_id, symbol, parent_id, order_id, fill_id, bar, side, qty_v, price_v, event_identity or identity, payload_json, utc_now()),
        )
        conn.execute("UPDATE orders SET status='CONFIRMED', confirmed_fill_id=?, confirmed_at_utc=? WHERE account_run_id=? AND order_id=?",
                     (fill_id, utc_now(), account_run_id, order_id))
        return {"status": "ok"}


def _insert_incident(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str | None, symbol: str | None,
                     order_id: str | None, fill_id: str | None, category: str, expected: Any, received: Any,
                     resolution_status: str) -> None:
    conn.execute(
        """INSERT INTO accounting_incidents(account_run_id,event_identity,symbol,order_id,fill_id,category,
               expected_json,received_json,resolution_status,created_at_utc)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (account_run_id, event_identity, symbol, order_id, fill_id, category,
         json.dumps(expected, sort_keys=True) if expected is not None else None,
         json.dumps(received, sort_keys=True) if received is not None else None,
         resolution_status, utc_now()),
    )


def record_incident(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str | None = None, symbol: str | None = None,
                    order_id: str | None = None, fill_id: str | None = None, category: str, expected: Any = None,
                    received: Any = None, resolution_status: str = "recorded") -> None:
    with transaction(conn):
        _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity, symbol=symbol,
                         order_id=order_id, fill_id=fill_id, category=category, expected=expected, received=received,
                         resolution_status=resolution_status)


def ensure_instrument(conn: sqlite3.Connection, *, account_run_id: str, symbol: str, currency: str | None = None,
                      quote_currency: str | None = None, contract_multiplier: float = 1.0) -> None:
    with transaction(conn):
        conn.execute(
            """INSERT OR IGNORE INTO instruments(account_run_id,symbol,currency,quote_currency,contract_multiplier,active)
               VALUES (?,?,?,?,?,1)""",
            (account_run_id, symbol, currency, quote_currency, float(contract_multiplier)),
        )

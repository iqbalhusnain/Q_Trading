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
    """Transaction context.

    Supports a single outer atomic transaction. If already in a transaction,
    uses a SAVEPOINT so callers can compose without nested BEGIN/COMMIT.
    """
    if conn.in_transaction:
        sp = f"sp_{os.urandom(4).hex()}"
        conn.execute(f"SAVEPOINT {sp};")
        try:
            yield conn
        except Exception:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp};")
            conn.execute(f"RELEASE SAVEPOINT {sp};")
            raise
        else:
            conn.execute(f"RELEASE SAVEPOINT {sp};")
    else:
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


def _canonical_fill_payload(*, account_run_id, symbol, parent_id, order_id, fill_id, bar, execution_ts_utc, side, qty, price, fees_usd, multiplier,
                            quote_to_usd_rate=None, fx_source_symbol=None, fx_source_price=None, fx_source_ts=None, fx_direction=None):
    return {
        "account_run_id": str(account_run_id),
        "symbol": str(symbol),
        "parent_id": None if parent_id is None else int(parent_id),
        "order_id": str(order_id),
        "fill_id": str(fill_id),
        "bar": None if bar is None else int(bar),
        "execution_ts_utc": None if execution_ts_utc is None else str(execution_ts_utc),
        "side": str(side),
        "qty": float(qty),
        "price": float(price),
        "fees_usd": float(fees_usd),
        "multiplier": float(multiplier),
        "quote_to_usd_rate": None if quote_to_usd_rate is None else float(quote_to_usd_rate),
        "fx_source_symbol": None if fx_source_symbol is None else str(fx_source_symbol),
        "fx_source_price": None if fx_source_price is None else float(fx_source_price),
        "fx_source_ts": None if fx_source_ts is None else str(fx_source_ts),
        "fx_direction": None if fx_direction is None else str(fx_direction),
    }


def record_fill(conn: sqlite3.Connection, *, account_run_id: str, symbol: str, parent_id: int | None, order_id: str,
                fill_id: str, bar: int | None, side: str, qty: float, price: float, event_identity: str | None = None,
                payload: dict[str, Any] | None = None, execution_ts_utc: str | None = None, fees_usd: float = 0.0,
                multiplier: float = 1.0, quote_to_usd_rate: float | None = None, realized_pnl_usd: float | None = None,
                cash_after_usd: float | None = None, equity_after_usd: float | None = None, fx_source_json: dict[str, Any] | None = None,
                local_order_id: str | None = None) -> dict[str, Any]:
    """Durably record a confirmed fill. Idempotent on identical authoritative fields; rejects conflicts/invalid cases.

    Payload JSON is audit metadata only and never replaces authoritative financial field validation.
    """
    qty_v = _validate_financial(qty)
    if qty_v == 0:
        raise ValueError("zero qty")
    price_v = _validate_financial(price, positive=True)
    fees_v = _validate_financial(fees_usd)
    mult_v = _validate_financial(multiplier, positive=True)
    if side not in ("buy", "sell"):
        raise ValueError("invalid side")
    if bar is not None:
        bar = int(bar)
    if execution_ts_utc is not None:
        execution_ts_utc = str(execution_ts_utc)
    identity = f"{account_run_id}|{symbol}|{parent_id}|{order_id}|{fill_id}"
    # normalize FX fields from fx_source_json if present
    fx_source_symbol = None
    fx_source_price = None
    fx_source_ts = None
    fx_direction = None
    if fx_source_json:
        fx_source_symbol = fx_source_json.get('source_symbol') or fx_source_json.get('fx_source_symbol')
        fx_source_price = fx_source_json.get('source_price') or fx_source_json.get('fx_source_price')
        # Prefer precise observation timestamp; never discard intraday precision.
        fx_source_ts = fx_source_json.get('source_ts') or fx_source_json.get('fx_source_ts') or fx_source_json.get('observation_ts') or fx_source_json.get('source_date')
        fx_direction = fx_source_json.get('direction') or fx_source_json.get('fx_direction')
    if quote_to_usd_rate is not None:
        quote_to_usd_rate = _validate_financial(quote_to_usd_rate, positive=True)
    if fx_source_price is not None:
        fx_source_price = _validate_financial(fx_source_price, positive=True)
    # reject future FX observation (prefer precise timestamp; never discard intraday precision)
    if fx_source_ts is not None and execution_ts_utc is not None:
        from datetime import datetime, timezone
        def _parse_ts(v: str):
            vv = str(v).strip()
            if vv.endswith('Z'):
                vv = vv[:-1] + '+00:00'
            dt = datetime.fromisoformat(vv)
            if dt.tzinfo is None:
                # ambiguous in prospective mode; treat as UTC but require explicit format in validation
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        try:
            fx_s = str(fx_source_ts).strip()
            ex_s = str(execution_ts_utc).strip()
            # reject malformed/ambiguous basic format by requiring ISO-ish
            if len(fx_s) < 10:
                raise ValueError('malformed fx timestamp')
            if 'T' in fx_s:
                fxt = _parse_ts(fx_s)
                if 'T' not in ex_s:
                    # execution date-only; compare by date
                    if fxt.date().isoformat() > ex_s[:10]:
                        raise ValueError('future FX observation')
                else:
                    ext = _parse_ts(ex_s)
                    if fxt > ext:
                        raise ValueError('future FX observation')
                # consistency: if source_date also supplied, it must match timestamp date
                if fx_source_json and fx_source_json.get('source_date') is not None:
                    sd = str(fx_source_json.get('source_date'))[:10]
                    if sd != fxt.date().isoformat():
                        raise ValueError('contradictory fx source_date/source_ts')
            else:
                # date-only source timestamp
                if 'T' in ex_s:
                    ext = _parse_ts(ex_s)
                    if fx_s[:10] > ext.date().isoformat():
                        raise ValueError('future FX observation')
                else:
                    if fx_s[:10] > ex_s[:10]:
                        raise ValueError('future FX observation')
        except ValueError:
            # convert to durable rejection via incident
            with transaction(conn):
                _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                                 order_id=order_id, fill_id=fill_id, category='invalid_or_future_fx_timestamp',
                                 expected={'execution_ts_utc': str(execution_ts_utc)}, received={'fx_source_ts': str(fx_source_ts), 'fx_source': fx_source_json},
                                 resolution_status='rejected', dedupe=True)
            return {'status': 'rejected', 'reason': 'invalid_or_future_fx_timestamp',
                    'incident': {'account_run_id': account_run_id, 'event_identity': event_identity or identity, 'symbol': symbol,
                                 'order_id': order_id, 'fill_id': fill_id, 'category': 'invalid_or_future_fx_timestamp',
                                 'expected': {'execution_ts_utc': str(execution_ts_utc)}, 'received': {'fx_source_ts': str(fx_source_ts), 'fx_source': fx_source_json},
                                 'resolution_status': 'rejected'}}
    auth = _canonical_fill_payload(account_run_id=account_run_id, symbol=symbol, parent_id=parent_id, order_id=order_id,
                                   fill_id=fill_id, bar=bar, execution_ts_utc=execution_ts_utc, side=side, qty=qty_v,
                                   price=price_v, fees_usd=fees_v, multiplier=mult_v,
                                   quote_to_usd_rate=quote_to_usd_rate, fx_source_symbol=fx_source_symbol,
                                   fx_source_price=fx_source_price, fx_source_ts=fx_source_ts, fx_direction=fx_direction)
    stored_payload = {"authoritative": auth, "meta": payload or {}}
    payload_json = json.dumps(stored_payload, sort_keys=True)
    with transaction(conn):
        def _reject(category: str, *, expected: Any = None, received: Any = None, reason: str | None = None):
            evt = event_identity or identity
            _insert_incident(conn, account_run_id=account_run_id, event_identity=evt, symbol=symbol,
                             order_id=order_id, fill_id=fill_id, category=category,
                             expected=expected, received=received, resolution_status="rejected")
            return {
                "status": "rejected",
                "reason": reason or category,
                "incident": {
                    "account_run_id": account_run_id, "event_identity": evt, "symbol": symbol,
                    "order_id": order_id, "fill_id": fill_id, "category": category,
                    "expected": expected, "received": received, "resolution_status": "rejected",
                },
            }

        ar = conn.execute("SELECT account_run_id FROM account_runs WHERE account_run_id=?", (account_run_id,)).fetchone()
        if ar is None:
            raise ValueError("unknown account_run_id")
        order = conn.execute("SELECT * FROM orders WHERE account_run_id=? AND order_id=?", (account_run_id, order_id)).fetchone()
        if order is None:
            return _reject("unknown_order_id", expected=None, received=stored_payload)
        if order["status"] == "REJECTED":
            return _reject("rejected_order_cannot_accept_fill", expected={"status": "PENDING"}, received={"status": order["status"], "authoritative": auth})
        if order["parent_id"] is not None and parent_id is None:
            return _reject("missing_parent_id", expected={"parent_id": order["parent_id"]}, received={"parent_id": parent_id})

        existing_for_order = conn.execute("SELECT * FROM fills WHERE account_run_id=? AND order_id=?", (account_run_id, order_id)).fetchone()
        if order["status"] == "CONFIRMED" or existing_for_order is not None:
            if existing_for_order is not None and existing_for_order["fill_id"] == fill_id:
                existing_payload = json.loads(existing_for_order["payload_json"])
                existing_auth = existing_payload.get("authoritative")
                if existing_auth is None:
                    existing_auth = {
                        "account_run_id": str(account_run_id), "symbol": str(symbol),
                        "parent_id": None if existing_for_order["parent_id"] is None else int(existing_for_order["parent_id"]),
                        "order_id": str(order_id), "fill_id": str(fill_id),
                        "bar": None if existing_payload.get("bar") is None else int(existing_payload.get("bar")),
                        "execution_ts_utc": None,
                        "side": str(existing_payload.get("side")),
                        "qty": float(existing_payload.get("qty")),
                        "price": float(existing_payload.get("price")),
                        "fees_usd": 0.0, "multiplier": 1.0,
                    }
                _cmp_keys = list(existing_auth.keys()) if 'quote_to_usd_rate' not in existing_auth else list(auth.keys())
                existing_cmp = {k: existing_auth.get(k) for k in _cmp_keys}
                auth_cmp = {k: auth.get(k) for k in _cmp_keys}
                if existing_cmp != auth_cmp:
                    return _reject("conflicting_fill_identity", expected=existing_auth, received=auth)
                return {"status": "duplicate"}
            return _reject("completed_order_new_fill", expected={"order_id": order_id, "existing_fill_id": existing_for_order["fill_id"] if existing_for_order else None}, received=auth)

        if str(order["symbol"]) != str(symbol):
            return _reject("symbol_mismatch", expected={"symbol": order["symbol"]}, received={"symbol": symbol})
        if str(order["side"]) != str(side):
            return _reject("direction_mismatch", expected={"side": order["side"]}, received={"side": side})
        if abs(abs(qty_v) - abs(float(order["qty"]))) > 1e-9:
            return _reject("quantity_mismatch", expected={"qty": float(order["qty"])}, received={"qty": qty_v})
        if order["parent_id"] is not None and parent_id is not None and int(order["parent_id"]) != int(parent_id):
            return _reject("parent_mismatch", expected={"parent_id": order["parent_id"]}, received={"parent_id": parent_id})

        existing = conn.execute(
            "SELECT * FROM fills WHERE account_run_id=? AND symbol=? AND parent_id IS ? AND order_id=? AND fill_id=?",
            (account_run_id, symbol, parent_id, order_id, fill_id),
        ).fetchone()
        if existing is not None:
            existing_payload = json.loads(existing["payload_json"])
            existing_auth = existing_payload.get("authoritative")
            if existing_auth is None:
                existing_auth = {
                    "account_run_id": str(account_run_id), "symbol": str(symbol),
                    "parent_id": None if parent_id is None else int(parent_id),
                    "order_id": str(order_id), "fill_id": str(fill_id),
                    "bar": None if existing_payload.get("bar") is None else int(existing_payload.get("bar")),
                    "execution_ts_utc": None,
                    "side": str(existing_payload.get("side")),
                    "qty": float(existing_payload.get("qty")),
                    "price": float(existing_payload.get("price")),
                    "fees_usd": 0.0, "multiplier": 1.0,
                }
            if existing_auth != auth:
                _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity or identity, symbol=symbol,
                                 order_id=order_id, fill_id=fill_id, category="conflicting_fill_identity",
                                 expected=existing_auth, received=auth, resolution_status="rejected")
                return {"status": "rejected", "reason": "conflicting_fill_identity"}
            return {"status": "duplicate"}

        conn.execute(
            """INSERT INTO fills(account_run_id,symbol,parent_id,order_id,fill_id,bar,side,qty,price,event_identity,payload_json,created_at_utc,
                   local_order_id,execution_ts_utc,fees_usd,multiplier,quote_to_usd_rate,realized_pnl_usd,cash_after_usd,equity_after_usd,fx_source_json,
                   fx_source_symbol,fx_source_price,fx_source_ts,fx_direction)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_run_id, symbol, parent_id, order_id, fill_id, bar, side, qty_v, price_v, event_identity or identity, payload_json, utc_now(),
             local_order_id, execution_ts_utc, fees_v, mult_v, quote_to_usd_rate, realized_pnl_usd, cash_after_usd, equity_after_usd,
             json.dumps(fx_source_json, sort_keys=True) if fx_source_json is not None else None,
             fx_source_symbol, fx_source_price, fx_source_ts, fx_direction),
        )
        conn.execute("UPDATE orders SET status='CONFIRMED', confirmed_fill_id=?, confirmed_at_utc=? WHERE account_run_id=? AND order_id=?",
                     (fill_id, utc_now(), account_run_id, order_id))
        return {"status": "ok", "identity": identity, "authoritative": auth}


def _incident_exists(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str | None, symbol: str | None,
                     order_id: str | None, fill_id: str | None, category: str, expected: Any, received: Any,
                     resolution_status: str) -> bool:
    row = conn.execute(
        """SELECT 1 FROM accounting_incidents
            WHERE account_run_id=? AND COALESCE(event_identity,'')=COALESCE(?, '')
              AND COALESCE(symbol,'')=COALESCE(?, '') AND COALESCE(order_id,'')=COALESCE(?, '')
              AND COALESCE(fill_id,'')=COALESCE(?, '') AND category=?
              AND COALESCE(expected_json,'')=COALESCE(?, '') AND COALESCE(received_json,'')=COALESCE(?, '')
              AND resolution_status=?
            LIMIT 1""",
        (account_run_id, event_identity, symbol, order_id, fill_id, category,
         json.dumps(expected, sort_keys=True) if expected is not None else None,
         json.dumps(received, sort_keys=True) if received is not None else None,
         resolution_status),
    ).fetchone()
    return row is not None


def _insert_incident(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str | None, symbol: str | None,
                     order_id: str | None, fill_id: str | None, category: str, expected: Any, received: Any,
                     resolution_status: str, dedupe: bool = False) -> bool:
    if dedupe and _incident_exists(conn, account_run_id=account_run_id, event_identity=event_identity, symbol=symbol,
                                   order_id=order_id, fill_id=fill_id, category=category, expected=expected,
                                   received=received, resolution_status=resolution_status):
        return False
    conn.execute(
        """INSERT INTO accounting_incidents(account_run_id,event_identity,symbol,order_id,fill_id,category,
               expected_json,received_json,resolution_status,created_at_utc)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (account_run_id, event_identity, symbol, order_id, fill_id, category,
         json.dumps(expected, sort_keys=True) if expected is not None else None,
         json.dumps(received, sort_keys=True) if received is not None else None,
         resolution_status, utc_now()),
    )
    return True


def record_incident(conn: sqlite3.Connection, *, account_run_id: str, event_identity: str | None = None, symbol: str | None = None,
                    order_id: str | None = None, fill_id: str | None = None, category: str, expected: Any = None,
                    received: Any = None, resolution_status: str = "recorded", dedupe: bool = False) -> bool:
    with transaction(conn):
        return _insert_incident(conn, account_run_id=account_run_id, event_identity=event_identity, symbol=symbol,
                         order_id=order_id, fill_id=fill_id, category=category, expected=expected, received=received,
                         resolution_status=resolution_status, dedupe=dedupe)


def ensure_instrument(conn: sqlite3.Connection, *, account_run_id: str, symbol: str, currency: str | None = None,
                      quote_currency: str | None = None, contract_multiplier: float = 1.0) -> None:
    with transaction(conn):
        conn.execute(
            """INSERT OR IGNORE INTO instruments(account_run_id,symbol,currency,quote_currency,contract_multiplier,active)
               VALUES (?,?,?,?,?,1)""",
            (account_run_id, symbol, currency, quote_currency, float(contract_multiplier)),
        )

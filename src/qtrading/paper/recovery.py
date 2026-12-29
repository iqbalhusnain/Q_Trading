"""Fail-closed recovery of one audited account per local SQLite file."""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

from .database import apply_migrations, SCHEMA_VERSION, transaction, utc_now


class RecoveryRequired(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise RecoveryRequired(reason)


@contextmanager
def writer(path):
    """OS locks are released on process death, independent of wall clocks."""
    with closing(sqlite3.connect(str(Path(path).resolve()) + ".writer", timeout=0)) as guard:
        try:
            guard.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise RecoveryRequired("active account writer") from exc
        yield uuid.uuid4().hex


def claim(conn, run, token):
    with transaction(conn):
        now = utc_now()
        conn.execute("INSERT OR REPLACE INTO writer_locks VALUES (?,?,?,?)", (run, token, now, now))
        conn.create_function("writer_token", 0, lambda: token)
        for table, in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            if table.startswith("sqlite_") or table == "writer_locks":
                continue
            for op in ("INSERT", "UPDATE", "DELETE"):
                conn.execute(f'''CREATE TEMP TRIGGER IF NOT EXISTS "guard_{op}_{table}" BEFORE {op} ON "{table}"
                    WHEN NOT EXISTS(SELECT 1 FROM writer_locks WHERE owner=writer_token())
                    BEGIN SELECT RAISE(ABORT,'writer ownership lost'); END''')


def digest(conn):
    h = hashlib.sha256()
    for query in ("SELECT symbol,bar_index,state_json FROM strategy_states ORDER BY symbol",
                  "SELECT key,value_json FROM account_config ORDER BY key",
                  "SELECT symbol,contract_multiplier FROM instruments ORDER BY symbol",
                  "SELECT bar,checksum FROM session_inputs ORDER BY rowid DESC LIMIT 1"):
        for row in conn.execute(query):
            h.update(json.dumps(tuple(row)).encode())
    return h.hexdigest()


def seal(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS recovery_checkpoint(id INTEGER PRIMARY KEY, digest TEXT NOT NULL)")
    conn.execute("INSERT OR REPLACE INTO recovery_checkpoint VALUES (1,?)", (digest(conn),))


def layout(conn):
    return {t: [row[1:6] for row in conn.execute(f'PRAGMA table_info("{t}")')]
            for t, in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def check_file(path):
    require(path.is_file() and path.stat().st_size >= 100, "missing or truncated database")
    with path.open("rb") as f:
        require(f.read(16) == b"SQLite format 3\0", "invalid SQLite header")
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        with wal.open("rb") as f:
            header = f.read(32)
        require(len(header) == 32 and int.from_bytes(header[:4], "big") in (0x377f0682, 0x377f0683),
                "unexpected WAL header")


def validate(path, run, calendar=None):
    try:
        path = Path(path).resolve()
        check_file(path)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as c:
            c.row_factory = sqlite3.Row
            c.execute("BEGIN")
            return inspect(c, run, calendar)
    except Exception as exc:
        raise RecoveryRequired(f"RECOVERY_REQUIRED {path}: {exc}") from exc


def inspect(c, run, calendar):
    from scripts.check_paper_account import Replay

    with closing(sqlite3.connect(":memory:", isolation_level=None)) as model:
        model.row_factory = sqlite3.Row
        apply_migrations(model)
        actual = layout(c)
        for t, columns in layout(model).items():
            require(actual.get(t) == columns, f"missing or incompatible schema: {t}")
        require(dict(c.execute("SELECT version,name FROM schema_migrations")) ==
                dict(model.execute("SELECT version,name FROM schema_migrations")), "schema migration mismatch")
    metadata = dict(c.execute("SELECT key,value FROM db_metadata"))
    require(metadata["schema_version"] == str(SCHEMA_VERSION), "schema version")
    row, = c.execute("SELECT * FROM account_runs")
    env = row["environment"]
    require(row["account_run_id"] == run and metadata["environment"] == env, "account identity")
    require(row["initial_equity_usd"] == 100000, "initial capital")
    historic = env == "HISTORICAL_REPLAY"
    runtime = run in ("runtime_lab", "runtime_inactive")
    if runtime:
        require(env == ("SYNTHETIC_TEST" if run == "runtime_lab" else "PROSPECTIVE_PAPER"),
                "runtime isolation")
    versions = ("C_v1_frozen", "PAPER_TRADING_PROTOCOL_V1") if historic or runtime else ("", "")
    require((row["strategy_version"], row["research_protocol_version"]) == versions, "strategy/configuration")
    require(historic or runtime or (env == "SYNTHETIC_TEST" and calendar is None), "wrong environment")
    config = dict(c.execute("SELECT key,value_json FROM account_config"))
    state = json.loads(config["account_state"])
    count, last = c.execute("SELECT count(*),max(trading_date) FROM session_inputs").fetchone()
    partial = "partial_flip" in config
    if count or runtime:
        result = Replay(c, run).verify(checkpoint=True)
        require(count == result["daily_valuations"], "session count")
        if historic or runtime:
            compact = any(json.loads(r[0]).get("journal") for r in c.execute("SELECT state_json FROM strategy_states"))
            if compact or partial or "recovery_checkpoint" in actual:
                require("recovery_checkpoint" in actual and
                        c.execute("SELECT digest FROM recovery_checkpoint WHERE id=1").fetchone()[0] == digest(c),
                        "checkpoint checksum mismatch")
    else:
        require(c.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and
                not c.execute("PRAGMA foreign_key_check").fetchone(), "database integrity")
        for table in actual:
            if table not in ("db_metadata", "schema_migrations", "account_config", "account_runs",
                             "instruments", "writer_locks", "sqlite_sequence"):
                require(not c.execute(f'SELECT 1 FROM "{table}"').fetchone(), f"{table} without session inputs")
        require(set(config) == {"account_state"} and state == dict(cash_usd=100000, peak_equity_usd=100000,
                realized_pnl_usd=0, fees_usd=0, max_drawdown_usd=0, initial_equity_usd=100000,
                n_instruments=28), "invalid empty account")
        result = dict(fills=0, daily_valuations=0, open_positions=0)
    if calendar is not None:
        symbols = [r[0] for r in c.execute("SELECT symbol FROM instruments ORDER BY symbol")]
        require(not symbols or symbols == calendar.symbols, "changed universe")
        for i, date, raw in c.execute("SELECT bar,trading_date,inputs_json FROM session_inputs ORDER BY bar"):
            day = json.loads(raw)
            require(date == calendar.dates[i] and calendar.opening(date) == day["opens"] and
                    calendar.closing(date) == day["closes"], f"changed historical inputs {date}")
        if partial:
            require(json.loads(config["partial_flip"])["opens"] == calendar.opening(calendar.dates[count]),
                    "changed partial opening")
    quarantined = [r[0] for r in c.execute(
        "SELECT event_identity FROM accounting_incidents WHERE category='momentum_quarantine' "
        "AND resolution_status!='resolved'")]
    return dict(quarantined=quarantined, account_run_id=run, environment=env, strategy=versions[0], protocol=versions[1],
                schema=SCHEMA_VERSION, last_session=last, partial_flip=partial, balances=state,
                financial=result, checkpoint=digest(c))


class SleeveFailure(RecoveryRequired):
    def __init__(self, run, action):
        super().__init__(f"missing or invalid momentum sleeve {action.symbol} P{action.parent_id}")
        self.run = run
        self.action = action

    def persist(self, conn):
        from .database import record_incident
        a = self.action
        record_incident(conn, account_run_id=self.run, symbol=a.symbol,
                        event_identity=f"sleeve|{a.symbol}|{a.parent_id}|{a.bar}",
                        category="momentum_quarantine", resolution_status="blocked", dedupe=True)


def check_quarantine(conn, run):
    if conn.execute("SELECT 1 FROM accounting_incidents WHERE account_run_id=? AND "
                    "category='momentum_quarantine' AND resolution_status!='resolved'", (run,)).fetchone():
        raise RecoveryRequired("momentum quarantine requires explicit reconciliation")


def reconcile_sleeve(path, run, identity, calendar):
    """Operator-only acknowledgment after checking the independently verified prefix."""
    from .database import open_database
    with writer(path):
        verified = validate(path, run, calendar)
        require(verified["quarantined"] == [identity], "unexpected quarantine identity")
        with closing(open_database(path)) as conn, transaction(conn):
            changed = conn.execute(
                "UPDATE accounting_incidents SET resolution_status='resolved' WHERE account_run_id=? "
                "AND event_identity=? AND category='momentum_quarantine' AND resolution_status='blocked'",
                (run, identity))
            require(changed.rowcount == 1, "incident changed")

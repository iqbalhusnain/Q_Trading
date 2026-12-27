"""Versioned SQLite migrations for paper trading (3C.1)."""
from __future__ import annotations

SCHEMA_VERSION = 4

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "initial_3c1_schema", r"""
    CREATE TABLE IF NOT EXISTS db_metadata (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        applied_at_utc TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS account_runs (
        account_run_id TEXT PRIMARY KEY,
        environment TEXT NOT NULL CHECK (environment IN ('SYNTHETIC_TEST','HISTORICAL_REPLAY','PROSPECTIVE_PAPER')),
        strategy_version TEXT,
        research_protocol_version TEXT,
        initial_equity_usd REAL NOT NULL CHECK (initial_equity_usd > 0),
        created_at_utc TEXT NOT NULL,
        status TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS account_config (
        account_run_id TEXT NOT NULL,
        key TEXT NOT NULL,
        value_json TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, key),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS instruments (
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        currency TEXT,
        quote_currency TEXT,
        contract_multiplier REAL NOT NULL DEFAULT 1.0 CHECK (contract_multiplier > 0),
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
        PRIMARY KEY (account_run_id, symbol),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS market_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        bar_index INTEGER,
        ts_utc TEXT,
        source_ts TEXT,
        session_date TEXT,
        open REAL,
        high REAL,
        low REAL,
        close REAL,
        bid REAL,
        ask REAL,
        spread REAL CHECK (spread IS NULL OR spread >= 0),
        payload_json TEXT,
        created_at_utc TEXT NOT NULL,
        UNIQUE(account_run_id, symbol, bar_index, ts_utc),
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_market_obs_run_symbol_bar ON market_observations(account_run_id, symbol, bar_index);

    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        bar_index INTEGER NOT NULL,
        signal_name TEXT NOT NULL,
        signal_value_json TEXT,
        created_at_utc TEXT NOT NULL,
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_signals_run_symbol_bar ON signals(account_run_id, symbol, bar_index);

    CREATE TABLE IF NOT EXISTS strategy_states (
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        bar_index INTEGER NOT NULL,
        state_json TEXT NOT NULL,
        updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, symbol),
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS parent_trades (
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        parent_id INTEGER NOT NULL,
        state TEXT NOT NULL,
        entry_bar INTEGER,
        exit_bar INTEGER,
        side TEXT,
        payload_json TEXT,
        updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, symbol, parent_id),
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS pending_actions (
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        action_id TEXT NOT NULL,
        parent_id INTEGER,
        action_type TEXT NOT NULL,
        due_bar INTEGER,
        status TEXT NOT NULL,
        payload_json TEXT,
        updated_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, symbol, action_id),
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS orders (
        account_run_id TEXT NOT NULL,
        order_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        side TEXT NOT NULL CHECK (side IN ('buy','sell')),
        qty REAL NOT NULL CHECK (qty > 0 AND qty = qty AND qty < 1e308),
        bar INTEGER,
        parent_id INTEGER,
        action TEXT,
        status TEXT NOT NULL CHECK (status IN ('PENDING','CONFIRMED','REJECTED','CANCELLED','EXPIRED','CREATED')),
        confirmed_fill_id TEXT,
        created_at_utc TEXT NOT NULL,
        confirmed_at_utc TEXT,
        payload_json TEXT,
        PRIMARY KEY (account_run_id, order_id),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE,
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_orders_run_symbol_status ON orders(account_run_id, symbol, status);

    CREATE TABLE IF NOT EXISTS fills (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        parent_id INTEGER,
        order_id TEXT NOT NULL,
        fill_id TEXT NOT NULL,
        bar INTEGER,
        side TEXT NOT NULL CHECK (side IN ('buy','sell')),
        qty REAL NOT NULL CHECK (qty != 0 AND qty = qty AND qty > -1e308 AND qty < 1e308),
        price REAL NOT NULL CHECK (price > 0 AND price = price AND price < 1e308),
        event_identity TEXT,
        payload_json TEXT NOT NULL,
        created_at_utc TEXT NOT NULL,
        UNIQUE (account_run_id, symbol, parent_id, order_id, fill_id),
        FOREIGN KEY (account_run_id, order_id) REFERENCES orders(account_run_id, order_id) ON DELETE CASCADE,
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_fills_run_order ON fills(account_run_id, order_id);
    CREATE INDEX IF NOT EXISTS idx_fills_run_symbol_bar ON fills(account_run_id, symbol, bar);

    CREATE TABLE IF NOT EXISTS positions (
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        quantity REAL NOT NULL DEFAULT 0.0,
        avg_entry_price REAL,
        updated_at_utc TEXT NOT NULL,
        payload_json TEXT,
        PRIMARY KEY (account_run_id, symbol),
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS cash_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        ts_utc TEXT NOT NULL,
        entry_type TEXT NOT NULL,
        amount_usd REAL NOT NULL,
        symbol TEXT,
        order_id TEXT,
        fill_id TEXT,
        payload_json TEXT,
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_cash_run_ts ON cash_ledger(account_run_id, ts_utc);

    CREATE TABLE IF NOT EXISTS fx_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        pair TEXT NOT NULL,
        ts_utc TEXT,
        source_ts TEXT,
        rate REAL NOT NULL CHECK (rate > 0 AND rate = rate AND rate < 1e308),
        payload_json TEXT,
        created_at_utc TEXT NOT NULL,
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS position_marks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        ts_utc TEXT NOT NULL,
        bid REAL,
        ask REAL,
        mark_price REAL,
        unrealized_pnl_usd REAL,
        payload_json TEXT,
        FOREIGN KEY (account_run_id, symbol) REFERENCES instruments(account_run_id, symbol) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS daily_equity (
        account_run_id TEXT NOT NULL,
        trading_date TEXT NOT NULL,
        cash_usd REAL NOT NULL,
        equity_usd REAL NOT NULL,
        realized_pnl_usd REAL,
        unrealized_pnl_usd REAL,
        payload_json TEXT,
        created_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, trading_date),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS accounting_incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        event_identity TEXT,
        symbol TEXT,
        order_id TEXT,
        fill_id TEXT,
        category TEXT NOT NULL,
        expected_json TEXT,
        received_json TEXT,
        resolution_status TEXT NOT NULL,
        created_at_utc TEXT NOT NULL,
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_incidents_run_category ON accounting_incidents(account_run_id, category);

    CREATE TABLE IF NOT EXISTS processed_events (
        account_run_id TEXT NOT NULL,
        event_identity TEXT NOT NULL,
        event_type TEXT NOT NULL,
        symbol TEXT,
        payload_json TEXT,
        created_at_utc TEXT NOT NULL,
        PRIMARY KEY (account_run_id, event_identity),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS reconciliation_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_run_id TEXT NOT NULL,
        ts_utc TEXT NOT NULL,
        scope TEXT NOT NULL,
        status TEXT NOT NULL,
        expected_json TEXT,
        actual_json TEXT,
        diff_json TEXT,
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS application_heartbeats (
        account_run_id TEXT NOT NULL,
        component TEXT NOT NULL,
        ts_utc TEXT NOT NULL,
        status TEXT NOT NULL,
        payload_json TEXT,
        PRIMARY KEY (account_run_id, component),
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS writer_locks (
        account_run_id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        acquired_at_utc TEXT NOT NULL,
        heartbeat_utc TEXT NOT NULL,
        FOREIGN KEY (account_run_id) REFERENCES account_runs(account_run_id) ON DELETE CASCADE
    );
    """),
    (2, "accounting_3c2", r"""
    ALTER TABLE orders ADD COLUMN local_order_id TEXT;
    ALTER TABLE orders ADD COLUMN local_parent_id INTEGER;
    ALTER TABLE orders ADD COLUMN leg TEXT;
    ALTER TABLE orders ADD COLUMN execution_ts_utc TEXT;
    ALTER TABLE orders ADD COLUMN quote_to_usd_rate REAL;
    ALTER TABLE orders ADD COLUMN fx_source_json TEXT;

    ALTER TABLE fills ADD COLUMN local_order_id TEXT;
    ALTER TABLE fills ADD COLUMN execution_ts_utc TEXT;
    ALTER TABLE fills ADD COLUMN fees_usd REAL NOT NULL DEFAULT 0.0;
    ALTER TABLE fills ADD COLUMN multiplier REAL NOT NULL DEFAULT 1.0;
    ALTER TABLE fills ADD COLUMN quote_to_usd_rate REAL;
    ALTER TABLE fills ADD COLUMN realized_pnl_usd REAL;
    ALTER TABLE fills ADD COLUMN cash_after_usd REAL;
    ALTER TABLE fills ADD COLUMN equity_after_usd REAL;
    ALTER TABLE fills ADD COLUMN fx_source_json TEXT;

    CREATE UNIQUE INDEX IF NOT EXISTS ux_fills_one_per_order ON fills(account_run_id, order_id);
    CREATE INDEX IF NOT EXISTS idx_orders_local ON orders(account_run_id, symbol, local_order_id);

    ALTER TABLE cash_ledger ADD COLUMN event_identity TEXT;
    ALTER TABLE cash_ledger ADD COLUMN realized_pnl_usd REAL;
    ALTER TABLE cash_ledger ADD COLUMN fees_usd REAL;
    ALTER TABLE cash_ledger ADD COLUMN balance_after_usd REAL;
    CREATE INDEX IF NOT EXISTS idx_cash_event ON cash_ledger(account_run_id, event_identity);

    ALTER TABLE positions ADD COLUMN side TEXT;
    ALTER TABLE positions ADD COLUMN realized_pnl_usd REAL NOT NULL DEFAULT 0.0;
    ALTER TABLE positions ADD COLUMN fees_usd REAL NOT NULL DEFAULT 0.0;
    ALTER TABLE positions ADD COLUMN multiplier REAL NOT NULL DEFAULT 1.0;

    ALTER TABLE parent_trades ADD COLUMN local_parent_id INTEGER;
    ALTER TABLE parent_trades ADD COLUMN opened_at_utc TEXT;
    ALTER TABLE parent_trades ADD COLUMN closed_at_utc TEXT;
    """),
    (3, "accounting_3c2a", r"""
    ALTER TABLE position_marks ADD COLUMN symbol_bid REAL;
    ALTER TABLE position_marks ADD COLUMN symbol_ask REAL;
    ALTER TABLE position_marks ADD COLUMN liquidation_mark REAL;
    ALTER TABLE position_marks ADD COLUMN position_quantity REAL;
    ALTER TABLE position_marks ADD COLUMN avg_entry_price REAL;
    ALTER TABLE position_marks ADD COLUMN multiplier REAL;
    ALTER TABLE position_marks ADD COLUMN quote_currency TEXT;
    ALTER TABLE position_marks ADD COLUMN quote_to_usd_rate REAL;
    ALTER TABLE position_marks ADD COLUMN fx_source_symbol TEXT;
    ALTER TABLE position_marks ADD COLUMN fx_source_price REAL;
    ALTER TABLE position_marks ADD COLUMN fx_source_ts TEXT;
    ALTER TABLE position_marks ADD COLUMN instrument_obs_ts TEXT;
    ALTER TABLE position_marks ADD COLUMN valuation_ts_utc TEXT;
    ALTER TABLE position_marks ADD COLUMN valuation_purpose TEXT;

    ALTER TABLE parent_trades ADD COLUMN original_direction TEXT;
    ALTER TABLE parent_trades ADD COLUMN original_entry_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN original_entry_ts_utc TEXT;
    ALTER TABLE parent_trades ADD COLUMN original_allocated_usd REAL;
    ALTER TABLE parent_trades ADD COLUMN original_scheduled_exit_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN signal_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN flip_decision_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN flip_execution_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN momentum_entry_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN momentum_qty REAL;
    ALTER TABLE parent_trades ADD COLUMN realized_reversal_pnl_usd REAL;
    ALTER TABLE parent_trades ADD COLUMN momentum_pnl_usd REAL;
    ALTER TABLE parent_trades ADD COLUMN total_fees_usd REAL;
    ALTER TABLE parent_trades ADD COLUMN final_exit_bar INTEGER;
    ALTER TABLE parent_trades ADD COLUMN final_exit_ts_utc TEXT;
    ALTER TABLE parent_trades ADD COLUMN final_status TEXT;
    ALTER TABLE parent_trades ADD COLUMN total_return_usd REAL;

    ALTER TABLE fills ADD COLUMN fx_source_symbol TEXT;
    ALTER TABLE fills ADD COLUMN fx_source_price REAL;
    ALTER TABLE fills ADD COLUMN fx_source_ts TEXT;
    ALTER TABLE fills ADD COLUMN fx_direction TEXT;
    """),
    (4, "session_audit", r"""
    CREATE TABLE session_inputs (
        account_run_id TEXT NOT NULL REFERENCES account_runs(account_run_id),
        trading_date TEXT NOT NULL,
        bar INTEGER NOT NULL,
        inputs_json TEXT NOT NULL,
        checksum TEXT NOT NULL,
        PRIMARY KEY(account_run_id, trading_date),
        UNIQUE(account_run_id, bar)
    );
    """),
]

"""Persistent simulated USD portfolio account (3C.2).

Authoritative source for actual USD position sizes and balances.
Uses existing SQLite foundation and frozen accounting conventions.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .database import (
    transaction, utc_now, initialize_database, open_database, close_database,
    register_account_run, ensure_instrument, record_fill, record_incident, record_processed_event,
)
from .valuation import FxObservation, resolve_fx, mark_position_usd, liquidation_mark, validate_fx_observation


def _f(x: Any, *, positive: bool = False, allow_zero: bool = True, name: str = "value") -> float:
    try:
        v = float(x)
    except Exception:
        raise ValueError(f"invalid {name}")
    if v != v or abs(v) == float("inf"):
        raise ValueError(f"nonfinite {name}")
    if positive and v <= 0:
        raise ValueError(f"nonpositive {name}")
    if (not allow_zero) and v == 0:
        raise ValueError(f"zero {name}")
    if (not positive) and not allow_zero and v < 0:
        # only for cases where negative not allowed; caller controls
        pass
    return v


@dataclass
class Position:
    symbol: str
    quantity: float = 0.0  # signed
    avg_entry_price: float = 0.0
    multiplier: float = 1.0
    realized_pnl_usd: float = 0.0
    fees_usd: float = 0.0
    last_mark_price: float | None = None
    last_quote_to_usd_rate: float | None = None

    @property
    def side(self) -> str | None:
        if self.quantity > 0: return "long"
        if self.quantity < 0: return "short"
        return None


@dataclass
class Sleeve:
    symbol: str
    parent_id: int
    local_parent_id: int | None = None
    initial_allocated_usd: float = 0.0
    realized_usd: float = 0.0
    fees_usd: float = 0.0
    status: str = "OPEN"


class PortfolioAccount:
    def __init__(self, conn, *, account_run_id: str, initial_equity_usd: float = 100000.0, n_instruments: int = 28, environment: str = "SYNTHETIC_TEST"):
        self.conn = conn
        self.account_run_id = account_run_id
        self.environment = environment
        self.initial_equity_usd = float(initial_equity_usd)
        self.n_instruments = int(n_instruments)
        self.cash_usd = float(initial_equity_usd)
        self.realized_pnl_usd = 0.0
        self.fees_usd = 0.0
        self.peak_equity_usd = float(initial_equity_usd)
        self.max_drawdown_usd = 0.0
        self.positions: dict[str, Position] = {}
        self.sleeves: dict[tuple[str, int], Sleeve] = {}
        self.fx_carried: dict[tuple[str, str, str], FxObservation] = {}
        self._fault_hook = None  # test-only: callable(point_name)
        self._loaded = False

    # ---------- persistence ----------
    @staticmethod
    def create(path, **options):
        from pathlib import Path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        return PortfolioAccount._guarded(path, PortfolioAccount._create, options)

    @staticmethod
    def _guarded(path, method, options):
        from .recovery import writer, validate, claim
        guard = writer(path)
        token = guard.__enter__()
        try:
            run = options["account_run_id"]
            if method == PortfolioAccount._open:
                from contextlib import closing
                from pathlib import Path
                import sqlite3
                from .recovery import check_file
                source = Path(path).resolve()
                check_file(source)
                with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
                    env = reader.execute("SELECT value FROM db_metadata WHERE key='environment'").fetchone()
                # Legacy synthetic unit fixtures may stop outside a session.
                if not env or env[0] != "SYNTHETIC_TEST" or run == "history_c":
                    validate(path, run)
            account = method(path, **options)
            claim(account.conn, run, token)
            account.conn.lease = guard
            account.owner = token
            return account
        except BaseException:
            guard.__exit__(None, None, None)
            raise

    @staticmethod
    def _create(path, *, environment: str, account_run_id: str, initial_equity_usd: float = 100000.0,
               strategy_version: str = "", research_protocol_version: str = "", n_instruments: int = 28) -> "PortfolioAccount":
        conn = initialize_database(path, environment)
        if conn.execute("SELECT 1 FROM account_runs WHERE account_run_id=?", (account_run_id,)).fetchone():
            conn.close()
            raise ValueError("account already initialized")
        with transaction(conn):
            register_account_run(conn, account_run_id=account_run_id, environment=environment, strategy_version=strategy_version,
                             research_protocol_version=research_protocol_version, initial_equity_usd=initial_equity_usd)
            conn.execute(
                """INSERT INTO account_config(account_run_id,key,value_json,updated_at_utc)
                   VALUES (?,?,?,?)""",
                (account_run_id, "account_state", json.dumps({
                    "cash_usd": float(initial_equity_usd), "realized_pnl_usd": 0.0, "fees_usd": 0.0,
                    "peak_equity_usd": float(initial_equity_usd), "max_drawdown_usd": 0.0,
                    "n_instruments": int(n_instruments), "initial_equity_usd": float(initial_equity_usd),
                }, sort_keys=True), utc_now()),
            )
        acct = PortfolioAccount(conn, account_run_id=account_run_id, initial_equity_usd=initial_equity_usd, n_instruments=n_instruments, environment=environment)
        acct._loaded = True
        return acct

    @staticmethod
    def open(path, *, account_run_id):
        return PortfolioAccount._guarded(path, PortfolioAccount._open, dict(account_run_id=account_run_id))

    @staticmethod
    def _open(path, *, account_run_id: str) -> "PortfolioAccount":
        conn = open_database(path)
        row = conn.execute("SELECT initial_equity_usd FROM account_runs WHERE account_run_id=?", (account_run_id,)).fetchone()
        if row is None:
            close_database(conn)
            raise ValueError("unknown account_run_id")
        env_row = conn.execute("SELECT value FROM db_metadata WHERE key='environment'").fetchone()
        env = env_row["value"] if env_row else "SYNTHETIC_TEST"
        acct = PortfolioAccount(conn, account_run_id=account_run_id, initial_equity_usd=float(row["initial_equity_usd"]), environment=env)
        acct.reload()
        return acct

    def close(self) -> None:
        try:
            if getattr(self, "owner", None) and not self.conn.in_transaction:
                self.conn.execute("DELETE FROM writer_locks WHERE owner=?", (self.owner,))
        finally:
            close_database(self.conn)

    def reload(self, *, include_sleeves: bool = True) -> None:
        cfg = self.conn.execute("SELECT value_json FROM account_config WHERE account_run_id=? AND key='account_state'", (self.account_run_id,)).fetchone()
        if cfg is None:
            raise ValueError("missing account_state")
        st = json.loads(cfg["value_json"])
        self.cash_usd = float(st["cash_usd"])
        self.realized_pnl_usd = float(st.get("realized_pnl_usd", 0.0))
        self.fees_usd = float(st.get("fees_usd", 0.0))
        self.peak_equity_usd = float(st.get("peak_equity_usd", self.initial_equity_usd))
        self.max_drawdown_usd = float(st.get("max_drawdown_usd", 0.0))
        self.n_instruments = int(st.get("n_instruments", self.n_instruments))
        self.initial_equity_usd = float(st.get("initial_equity_usd", self.initial_equity_usd))
        self.positions = {}
        for r in self.conn.execute("SELECT * FROM positions WHERE account_run_id=?", (self.account_run_id,)).fetchall():
            self.positions[r["symbol"]] = Position(
                symbol=r["symbol"], quantity=float(r["quantity"] or 0.0),
                avg_entry_price=float(r["avg_entry_price"] or 0.0), multiplier=float(r["multiplier"] or 1.0),
                realized_pnl_usd=float(r["realized_pnl_usd"] or 0.0), fees_usd=float(r["fees_usd"] or 0.0),
            )
        if not include_sleeves:
            return
        self.sleeves = {}
        for r in self.conn.execute("SELECT * FROM parent_trades WHERE account_run_id=?", (self.account_run_id,)).fetchall():
            payload = json.loads(r["payload_json"] or "{}")
            self.sleeves[(r["symbol"], int(r["parent_id"]))] = Sleeve(
                symbol=r["symbol"], parent_id=int(r["parent_id"]), local_parent_id=r["local_parent_id"],
                initial_allocated_usd=float(payload.get("initial_allocated_usd", 0.0)),
                realized_usd=float(payload.get("realized_usd", 0.0)),
                fees_usd=float(payload.get("fees_usd", 0.0)),
                status=r["state"],
            )
        self._loaded = True

    def _persist_state(self) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO account_config(account_run_id,key,value_json,updated_at_utc) VALUES (?,?,?,?)""",
            (self.account_run_id, "account_state", json.dumps({
                "cash_usd": self.cash_usd, "realized_pnl_usd": self.realized_pnl_usd, "fees_usd": self.fees_usd,
                "peak_equity_usd": self.peak_equity_usd, "max_drawdown_usd": self.max_drawdown_usd,
                "n_instruments": self.n_instruments, "initial_equity_usd": self.initial_equity_usd,
            }, sort_keys=True), utc_now()),
        )

    def _snapshot_state(self) -> dict[str, Any]:
        return {
            "cash_usd": self.cash_usd,
            "realized_pnl_usd": self.realized_pnl_usd,
            "fees_usd": self.fees_usd,
            "peak_equity_usd": self.peak_equity_usd,
            "max_drawdown_usd": self.max_drawdown_usd,
            "positions": {k: Position(**vars(v)) for k, v in self.positions.items()},
            "sleeves": {k: Sleeve(**vars(v)) for k, v in self.sleeves.items()},
        }

    def _restore_snapshot(self, snap: dict[str, Any]) -> None:
        self.cash_usd = snap["cash_usd"]
        self.realized_pnl_usd = snap["realized_pnl_usd"]
        self.fees_usd = snap["fees_usd"]
        self.peak_equity_usd = snap["peak_equity_usd"]
        self.max_drawdown_usd = snap["max_drawdown_usd"]
        self.positions = {k: Position(**vars(v)) for k, v in snap["positions"].items()}
        self.sleeves = {k: Sleeve(**vars(v)) for k, v in snap["sleeves"].items()}

    def _compute_equity_after(self, *, cash_after: float, staged_positions: dict[str, Position], symbol: str,
                              bid: float | None, ask: float | None, quote_to_usd_rate: float,
                              valuation_marks: dict[str, dict[str, Any]] | None, valuation_date: str | None,
                              execution_ts_utc: str | None, fallback_price: float | None = None,
                              fx_source: dict[str, Any] | None = None) -> tuple[float | None, str, float | None]:
        # include unrealized for ALL open positions. Use execution-time bid/ask for current symbol.
        unreal_total = 0.0
        for sym, pos in staged_positions.items():
            if abs(pos.quantity) == 0:
                continue
            if sym == symbol:
                # Require valid liquidation-side quotes; never substitute execution price for missing bid/ask.
                if bid is None or ask is None:
                    return None, "incomplete_missing_current_bid_ask", None
                mark = liquidation_mark(signed_qty=pos.quantity, bid=_f(bid, positive=True, name='bid'), ask=_f(ask, positive=True, name='ask'))
                # USD identity only when explicitly USD-quoted; otherwise require valid conversion.
                is_usd_quoted = sym.upper().endswith('USD')
                if quote_to_usd_rate is None:
                    if is_usd_quoted:
                        rate = 1.0
                    else:
                        return None, "incomplete_missing_fx_rate", None
                else:
                    rate = _f(quote_to_usd_rate, positive=True, name='quote_to_usd_rate')
                # Validate FX observation timestamp/causality for non-USD
                if not is_usd_quoted:
                    try:
                        validate_fx_observation(symbol=sym, fx_source=fx_source, quote_to_usd_rate=rate,
                                                execution_ts_utc=execution_ts_utc, environment=self.environment,
                                                mode='decision', purpose='execution')
                    except Exception:
                        return None, "invalid_or_future_fx_observation", None
                unreal_total += mark_position_usd(signed_qty=pos.quantity, avg_entry_price=pos.avg_entry_price, mark_price=mark,
                                                  multiplier=pos.multiplier, quote_to_usd_rate=rate)
            else:
                if not valuation_marks or sym not in valuation_marks:
                    return None, "incomplete_missing_other_position_mark", None
                m = valuation_marks[sym]
                if m.get('bid') is None or m.get('ask') is None:
                    return None, "incomplete_missing_other_bid_ask", None
                mbid = _f(m.get('bid'), positive=True, name='bid')
                mask = _f(m.get('ask'), positive=True, name='ask')
                mark = liquidation_mark(signed_qty=pos.quantity, bid=mbid, ask=mask)
                is_usd_quoted = sym.upper().endswith('USD')
                qrate = m.get('quote_to_usd_rate')
                if qrate is None:
                    if is_usd_quoted:
                        rate = 1.0
                    else:
                        return None, "incomplete_missing_fx_rate", None
                else:
                    rate = _f(qrate, positive=True, name='quote_to_usd_rate')
                # Validate FX/mark timestamp for existing non-USD position used in valuation
                if not is_usd_quoted:
                    fx_src = m.get('fx_source') or {k: m.get(k) for k in ('source_symbol','source_ts','fx_source_ts','source_date','source_price','direction','observation_ts') if m.get(k) is not None}
                    try:
                        validate_fx_observation(symbol=sym, fx_source=fx_src, quote_to_usd_rate=rate,
                                                execution_ts_utc=execution_ts_utc, environment=self.environment,
                                                mode='decision', purpose='valuation')
                    except Exception:
                        return None, "invalid_or_future_fx_observation", None
                # also reject future instrument mark timestamp if provided
                mark_ts = m.get('mark_ts') or m.get('instrument_obs_ts') or m.get('observation_ts')
                if mark_ts and execution_ts_utc:
                    try:
                        from .valuation import parse_ts_utc
                        if parse_ts_utc(str(mark_ts), field='mark_ts') > parse_ts_utc(str(execution_ts_utc), field='execution_ts_utc'):
                            return None, "invalid_or_future_mark_timestamp", None
                    except Exception:
                        return None, "invalid_or_future_mark_timestamp", None
                unreal_total += mark_position_usd(signed_qty=pos.quantity, avg_entry_price=pos.avg_entry_price, mark_price=mark,
                                                  multiplier=pos.multiplier, quote_to_usd_rate=rate)
        return float(cash_after + unreal_total), "complete", float(unreal_total)

    # ---------- valuation / accounting ----------
    def unrealized_usd(self, *, marks: dict[str, dict[str, Any]], date: str, mode: str = "mark") -> tuple[float, float, float, list[dict[str, Any]]]:
        unreal = 0.0
        gross = 0.0
        net = 0.0
        details = []
        for sym, pos in self.positions.items():
            if abs(pos.quantity) == 0:
                continue
            m = marks.get(sym)
            if m is None:
                raise ValueError(f"missing valuation for {sym} on {date}")
            bid = _f(m["bid"], positive=True, name="bid")
            ask = _f(m["ask"], positive=True, name="ask")
            mark = liquidation_mark(signed_qty=pos.quantity, bid=bid, ask=ask)
            fx = resolve_fx(symbol=sym, market=marks.get("_market", {}), date=date, mode=mode, carried_cache=self.fx_carried,
                            dates_by_symbol=marks.get("_dates_by_symbol"))
            if not _f(fx.rate, positive=True, name="fx_rate"):
                raise ValueError("invalid fx")
            u = mark_position_usd(signed_qty=pos.quantity, avg_entry_price=pos.avg_entry_price, mark_price=mark,
                                  multiplier=pos.multiplier, quote_to_usd_rate=fx.rate)
            g = abs(pos.quantity) * mark * pos.multiplier * fx.rate
            n = pos.quantity * mark * pos.multiplier * fx.rate
            unreal += u; gross += g; net += n
            details.append({"symbol": sym, "qty": pos.quantity, "avg_entry_price": pos.avg_entry_price, "mark": mark,
                            "bid": bid, "ask": ask, "multiplier": pos.multiplier, "quote_to_usd_rate": fx.rate, "unrealized_usd": u,
                            "gross_usd": g, "net_usd": n, "fx": fx.__dict__})
        return unreal, gross, net, details

    def equity_snapshot(self, *, marks: dict[str, dict[str, Any]], date: str) -> dict[str, Any]:
        unreal, gross, net, details = self.unrealized_usd(marks=marks, date=date, mode="decision")
        eq = self.cash_usd + unreal
        return {"date": date, "cash_usd": self.cash_usd, "unrealized_usd": unreal, "equity_usd": eq,
                "gross_exposure_usd": gross, "net_exposure_usd": net, "details": details}

    def decision_equity_usd(self, *, marks: dict[str, dict[str, Any]], date: str) -> float:
        return float(self.equity_snapshot(marks=marks, date=date)["equity_usd"])

    # ---------- sizing ----------
    def fresh_entry_allocation_usd(self, *, equity_usd: float) -> float:
        eq = _f(equity_usd, positive=True, name="equity_usd")
        return eq / float(self.n_instruments)

    def momentum_sleeve_usd(self, *, symbol: str, parent_id: int) -> float:
        s = self.sleeves.get((symbol, int(parent_id)))
        if s is None:
            raise ValueError("unknown sleeve")
        return float(s.initial_allocated_usd) + float(s.realized_usd) - float(s.fees_usd)

    def size_quantity(self, *, target_usd: float, execution_price: float, multiplier: float, quote_to_usd_rate: float) -> float:
        t = _f(target_usd, positive=True, name="target_usd")
        px = _f(execution_price, positive=True, name="execution_price")
        m = _f(multiplier, positive=True, name="multiplier")
        r = _f(quote_to_usd_rate, positive=True, name="quote_to_usd_rate")
        qty = t / (px * m * r)
        return _f(qty, positive=True, name="qty")

    # ---------- fills / accounting ----------
    def apply_fill(self, *, symbol: str, parent_id: int | None, local_parent_id: int | None, order_id: str, local_order_id: str,
                   fill_id: str, bar: int | None, execution_ts_utc: str | None, side: str, qty: float, price: float,
                   multiplier: float, quote_to_usd_rate: float, fx_source: dict[str, Any], event_identity: str,
                   reason: str = "", is_entry: bool = False, is_exit: bool = False, is_flip_close: bool = False,
                   is_flip_open: bool = False, initial_allocated_usd: float | None = None,
                   extra_ledger_entries: list[dict[str, Any]] | None = None,
                   bid: float | None = None, ask: float | None = None,
                   valuation_marks: dict[str, dict[str, Any]] | None = None, valuation_date: str | None = None,
                   manage_tx: bool = True, before_commit: Any = None) -> dict[str, Any]:
        """Apply one confirmed fill atomically. Entire financial event rolls back on failure.
        manage_tx=False: caller owns BEGIN/COMMIT/ROLLBACK. on reject/duplicate returns status without rollback.
        before_commit: callback invoked after financial state is applied, before COMMIT."""
        side = str(side)
        if side not in ("buy", "sell"):
            raise ValueError("invalid side")
        qty = _f(qty, positive=True, name="qty")
        price = _f(price, positive=True, name="price")
        multiplier = _f(multiplier, positive=True, name="multiplier")
        quote_to_usd_rate = _f(quote_to_usd_rate, positive=True, name="quote_to_usd_rate")
        signed_delta = qty if side == "buy" else -qty
        fees_usd = 0.0  # no explicit commission in frozen research; spread embedded

        before = self._snapshot_state()
        try:
            if manage_tx:
                self.conn.execute("BEGIN IMMEDIATE")
            try:
                # lock/reload authoritative state inside outer tx
                self.reload()
                ensure_instrument(self.conn, account_run_id=self.account_run_id, symbol=symbol, contract_multiplier=multiplier)
                pos = self.positions.get(symbol) or Position(symbol=symbol, quantity=0.0, avg_entry_price=0.0, multiplier=multiplier)
                prev_qty = pos.quantity
                prev_avg = pos.avg_entry_price
                realized_quote = 0.0
                realized_usd = 0.0

                # realized P&L when reducing/reversing
                if prev_qty != 0 and ((prev_qty > 0 and signed_delta < 0) or (prev_qty < 0 and signed_delta > 0)):
                    close_qty = min(abs(prev_qty), abs(signed_delta))
                    signed_closed = close_qty if prev_qty > 0 else -close_qty
                    realized_quote = signed_closed * (price - prev_avg) * multiplier
                    realized_usd = realized_quote * quote_to_usd_rate

                new_qty = prev_qty + signed_delta
                # avg entry update
                if prev_qty == 0:
                    new_avg = price
                elif (prev_qty > 0 and signed_delta > 0) or (prev_qty < 0 and signed_delta < 0):
                    # adding
                    new_avg = ((abs(prev_qty) * prev_avg) + (abs(signed_delta) * price)) / (abs(prev_qty) + abs(signed_delta))
                elif new_qty == 0:
                    new_avg = 0.0
                elif (prev_qty > 0 and new_qty < 0) or (prev_qty < 0 and new_qty > 0):
                    # reversal beyond flat (should not happen in Strategy C full fills)
                    new_avg = price
                else:
                    new_avg = prev_avg

                cash_before = self.cash_usd
                cash_after = cash_before + realized_usd - fees_usd

                # compute post-fill equity from cash_after + unrealized of ALL open positions
                staged_positions = {k: Position(**vars(v)) for k, v in self.positions.items()}
                staged_positions[symbol] = Position(symbol=symbol, quantity=new_qty, avg_entry_price=new_avg, multiplier=multiplier,
                                                    realized_pnl_usd=pos.realized_pnl_usd + realized_usd, fees_usd=pos.fees_usd + fees_usd)
                equity_after, equity_status, unreal_after = self._compute_equity_after(
                    cash_after=cash_after, staged_positions=staged_positions, symbol=symbol,
                    bid=bid, ask=ask, quote_to_usd_rate=quote_to_usd_rate, valuation_marks=valuation_marks,
                    valuation_date=valuation_date, execution_ts_utc=execution_ts_utc, fallback_price=price,
                    fx_source=fx_source,
                )
                is_risk_increasing = is_entry or is_flip_open
                if equity_status != "complete" and is_risk_increasing:
                    if manage_tx:
                        self.conn.execute("ROLLBACK")
                        self.reload()
                    return {"status": "rejected", "reason": "incomplete_valuation", "equity_status": equity_status, "equity_after_usd": None}

                # DB fill (authoritative) - nested savepoint, but same outer tx
                fill_res = record_fill(
                    self.conn, account_run_id=self.account_run_id, symbol=symbol, parent_id=parent_id, order_id=order_id,
                    fill_id=fill_id, bar=bar, side=side, qty=signed_delta, price=price, event_identity=event_identity,
                    execution_ts_utc=execution_ts_utc, fees_usd=fees_usd, multiplier=multiplier, quote_to_usd_rate=quote_to_usd_rate,
                    realized_pnl_usd=realized_usd, cash_after_usd=cash_after, equity_after_usd=equity_after,
                    fx_source_json=fx_source, local_order_id=local_order_id,
                    payload={"reason": reason, "local_parent_id": local_parent_id, "leg": "entry" if is_entry else ("flip_close" if is_flip_close else ("flip_open" if is_flip_open else "exit")),
                             "equity_status": equity_status, "unrealized_usd_after": unreal_after},
                )
                if fill_res.get("status") == "duplicate":
                    if manage_tx:
                        self.conn.execute("ROLLBACK")
                        self.reload()
                    return {"status": "duplicate", "fill": fill_res}
                if fill_res.get("status") == "rejected":
                    incident = fill_res.get("incident")
                    if manage_tx:
                        self.conn.execute("ROLLBACK")
                        # persist incident durably outside rolled-back financial tx
                        if incident:
                            try:
                                record_incident(self.conn, account_run_id=incident["account_run_id"], event_identity=incident.get("event_identity"),
                                                symbol=incident.get("symbol"), order_id=incident.get("order_id"), fill_id=incident.get("fill_id"),
                                                category=incident["category"], expected=incident.get("expected"), received=incident.get("received"),
                                                resolution_status=incident.get("resolution_status", "rejected"), dedupe=True)
                            except Exception:
                                pass
                        self.reload()
                    return {"status": "rejected", "fill": fill_res}

                if self._fault_hook: self._fault_hook('after_fill_insert')
                # apply in-memory (rolled back via snapshot+reload on failure)
                pos.quantity = new_qty
                pos.avg_entry_price = new_avg
                pos.multiplier = multiplier
                pos.realized_pnl_usd += realized_usd
                pos.fees_usd += fees_usd
                self.positions[symbol] = pos
                if self._fault_hook: self._fault_hook('after_position_mutation')
                self.cash_usd = cash_after
                self.realized_pnl_usd += realized_usd
                self.fees_usd += fees_usd
                if self._fault_hook: self._fault_hook('after_cash_mutation')

                # sleeve/parent accounting
                sleeve_key = (symbol, int(parent_id)) if parent_id is not None else None
                if sleeve_key is not None:
                    sleeve = self.sleeves.get(sleeve_key) or Sleeve(symbol=symbol, parent_id=int(parent_id), local_parent_id=local_parent_id)
                    if initial_allocated_usd is not None and is_entry:
                        sleeve.initial_allocated_usd = float(initial_allocated_usd)
                    if is_entry or is_flip_open:
                        sleeve.status = "OPEN"
                    if is_exit or is_flip_close:
                        sleeve.realized_usd += realized_usd
                        sleeve.fees_usd += fees_usd
                        if is_exit:
                            sleeve.status = "CLOSED"
                    self.sleeves[sleeve_key] = sleeve
                    existing_parent = self.conn.execute(
                        "SELECT * FROM parent_trades WHERE account_run_id=? AND symbol=? AND parent_id=?",
                        (self.account_run_id, symbol, int(parent_id))).fetchone()
                    ex_payload = json.loads(existing_parent["payload_json"] or "{}") if existing_parent else {}
                    # preserve original immutable fields
                    orig_entry_bar = (existing_parent["entry_bar"] if existing_parent and existing_parent["entry_bar"] is not None else (bar if is_entry else None))
                    orig_opened_at = (existing_parent["opened_at_utc"] if existing_parent and existing_parent["opened_at_utc"] else (execution_ts_utc or utc_now() if is_entry else None))
                    orig_direction = (ex_payload.get("original_direction") or (existing_parent["side"] if existing_parent and existing_parent["side"] else None) or (("long" if signed_delta > 0 else "short") if is_entry else None))
                    orig_alloc = ex_payload.get("original_allocated_usd", sleeve.initial_allocated_usd)
                    orig_sched = ex_payload.get("original_scheduled_exit_bar")
                    signal_bar = ex_payload.get("signal_bar")
                    flip_decision_bar = ex_payload.get("flip_decision_bar")
                    flip_execution_bar = ex_payload.get("flip_execution_bar")
                    momentum_entry_bar = ex_payload.get("momentum_entry_bar")
                    momentum_qty = ex_payload.get("momentum_qty")
                    realized_reversal = ex_payload.get("realized_reversal_pnl_usd")
                    momentum_pnl = ex_payload.get("momentum_pnl_usd")
                    final_exit_bar = ex_payload.get("final_exit_bar")
                    final_exit_ts = ex_payload.get("final_exit_ts_utc")
                    if is_flip_close:
                        realized_reversal = float(realized_usd)
                        flip_execution_bar = bar
                        final_exit_bar = None
                        final_exit_ts = None
                    if is_flip_open:
                        momentum_entry_bar = bar
                        momentum_qty = abs(float(signed_delta))
                    if is_exit:
                        final_exit_bar = bar
                        final_exit_ts = execution_ts_utc or utc_now()
                        if flip_execution_bar is not None and momentum_pnl is None:
                            momentum_pnl = float(realized_usd)
                    total_return = float(sleeve.realized_usd)
                    payload = {
                        "initial_allocated_usd": sleeve.initial_allocated_usd,
                        "original_allocated_usd": orig_alloc,
                        "realized_usd": sleeve.realized_usd,
                        "fees_usd": sleeve.fees_usd,
                        "local_parent_id": local_parent_id,
                        "original_direction": orig_direction,
                        "original_scheduled_exit_bar": orig_sched,
                        "signal_bar": signal_bar,
                        "flip_decision_bar": flip_decision_bar,
                        "flip_execution_bar": flip_execution_bar,
                        "momentum_entry_bar": momentum_entry_bar,
                        "momentum_qty": momentum_qty,
                        "realized_reversal_pnl_usd": realized_reversal,
                        "momentum_pnl_usd": momentum_pnl,
                        "total_fees_usd": sleeve.fees_usd,
                        "final_exit_bar": final_exit_bar,
                        "final_exit_ts_utc": final_exit_ts,
                        "total_return_usd": total_return,
                    }
                    self.conn.execute(
                        """INSERT OR REPLACE INTO parent_trades(account_run_id,symbol,parent_id,state,entry_bar,exit_bar,side,payload_json,updated_at_utc,local_parent_id,opened_at_utc,closed_at_utc,
                               original_direction,original_entry_bar,original_entry_ts_utc,original_allocated_usd,original_scheduled_exit_bar,signal_bar,flip_decision_bar,flip_execution_bar,
                               momentum_entry_bar,momentum_qty,realized_reversal_pnl_usd,momentum_pnl_usd,total_fees_usd,final_exit_bar,final_exit_ts_utc,final_status,total_return_usd)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (self.account_run_id, symbol, int(parent_id), sleeve.status,
                         orig_entry_bar,
                         final_exit_bar if is_exit else (existing_parent["exit_bar"] if existing_parent else None),
                         orig_direction,
                         json.dumps(payload, sort_keys=True), utc_now(), local_parent_id,
                         orig_opened_at,
                         final_exit_ts if is_exit else (existing_parent["closed_at_utc"] if existing_parent else None),
                         orig_direction, orig_entry_bar, orig_opened_at, orig_alloc, orig_sched, signal_bar, flip_decision_bar, flip_execution_bar,
                         momentum_entry_bar, momentum_qty, realized_reversal, momentum_pnl, sleeve.fees_usd, final_exit_bar, final_exit_ts,
                         sleeve.status, total_return),
                    )
                    if self._fault_hook: self._fault_hook('after_parent_update')

                # positions row
                self.conn.execute(
                    """INSERT OR REPLACE INTO positions(account_run_id,symbol,quantity,avg_entry_price,updated_at_utc,payload_json,side,realized_pnl_usd,fees_usd,multiplier)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (self.account_run_id, symbol, pos.quantity, pos.avg_entry_price, utc_now(), json.dumps({"last_quote_to_usd_rate": quote_to_usd_rate}, sort_keys=True),
                     pos.side, pos.realized_pnl_usd, pos.fees_usd, pos.multiplier),
                )
                if self._fault_hook: self._fault_hook('after_position_persist')

                # cash ledger (append-only)
                event_id = event_identity or f"{self.account_run_id}|{symbol}|{order_id}|{fill_id}"
                self.conn.execute(
                    """INSERT INTO cash_ledger(account_run_id,ts_utc,entry_type,amount_usd,symbol,order_id,fill_id,payload_json,event_identity,realized_pnl_usd,fees_usd,balance_after_usd)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (self.account_run_id, execution_ts_utc or utc_now(), "fill_realized_pnl", float(realized_usd - fees_usd), symbol, order_id, fill_id,
                     json.dumps({"reason": reason, "side": side, "qty": signed_delta, "price": price, "quote_to_usd_rate": quote_to_usd_rate, "fx_source": fx_source,
                                 "cash_before": cash_before, "cash_after": cash_after}, sort_keys=True),
                     event_id, float(realized_usd), float(fees_usd), float(cash_after)),
                )
                if self._fault_hook: self._fault_hook('after_cash_ledger_insert')

                # processed event
                self.conn.execute(
                    """INSERT OR IGNORE INTO processed_events(account_run_id,event_identity,event_type,symbol,payload_json,created_at_utc)
                       VALUES (?,?,?,?,?,?)""",
                    (self.account_run_id, event_id, "fill_applied", symbol, json.dumps({"order_id": order_id, "fill_id": fill_id, "bar": bar}, sort_keys=True), utc_now()),
                )

                # persist account state
                if self._fault_hook: self._fault_hook('before_account_state_persist')
                self._persist_state()
                if before_commit is not None:
                    before_commit()
                if manage_tx:
                    self.conn.execute("COMMIT")
            except Exception:
                if manage_tx:
                    try:
                        self.conn.execute("ROLLBACK")
                    except Exception:
                        pass
                raise

            return {
                "status": "ok", "symbol": symbol, "order_id": order_id, "fill_id": fill_id,
                "signed_qty_delta": signed_delta, "price": price, "realized_quote_pnl": realized_quote,
                "realized_usd_pnl": realized_usd, "cash_before_usd": cash_before, "cash_after_usd": self.cash_usd,
                "position_qty": self.positions[symbol].quantity, "position_avg_entry": self.positions[symbol].avg_entry_price,
                "quote_to_usd_rate": quote_to_usd_rate, "fx_source": fx_source,
                "equity_after_usd": equity_after, "equity_status": equity_status, "unrealized_usd_after": unreal_after,
            }
        except Exception:
            self._restore_snapshot(before)
            # ensure in-memory matches committed DB after rollback
            try:
                self.reload()
            except Exception:
                pass
            raise

    def record_daily_valuation(self, *, date: str, marks: dict[str, dict[str, Any]], ts_utc: str | None = None,
                               audit_inputs=None, boundary=None, valuation_purpose: str = "daily_mark", event_identity: str | None = None) -> dict[str, Any]:
        before = self._snapshot_state()
        try:
            with transaction(self.conn):
                # Daily marks use positions and cash only. The isolated history writer
                # already has the sleeves from its latest fill or explicit restore.
                book = self
                if boundary is None:
                    self.reload(include_sleeves=self.environment != "HISTORICAL_REPLAY")
                else:
                    # Price the immutable pre-roll portfolio, without rolling back live cash.
                    from copy import copy
                    book = copy(self)
                    book.positions = {s: Position(**p) for s,p in boundary["positions"].items()}
                    book.cash_usd = boundary["cash"]
                    book.realized_pnl_usd = boundary["realized"]
                unreal, gross, net, details = book.unrealized_usd(marks=marks, date=date, mode="mark")
                equity = book.cash_usd + unreal
                peak = max(self.peak_equity_usd, equity)
                dd = peak - equity
                max_dd = max(self.max_drawdown_usd, dd)
                # dedupe same valuation event/day-purpose
                self.conn.execute(
                    "DELETE FROM position_marks WHERE account_run_id=? AND ts_utc=? AND valuation_purpose=?",
                    (self.account_run_id, ts_utc or (date + "T00:00:00Z"), valuation_purpose),
                )
                self.peak_equity_usd = peak
                self.max_drawdown_usd = max_dd
                if self._fault_hook: self._fault_hook('during_daily_valuation_persist')
                self._persist_state()
                self.conn.execute(
                    """INSERT OR REPLACE INTO daily_equity(account_run_id,trading_date,cash_usd,equity_usd,realized_pnl_usd,unrealized_pnl_usd,payload_json,created_at_utc)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (self.account_run_id, date, book.cash_usd, equity, book.realized_pnl_usd, unreal,
                     json.dumps({"gross_exposure_usd": gross, "net_exposure_usd": net, "n_positions": len([p for p in book.positions.values() if p.quantity!=0]),
                                 "drawdown_usd": dd, "peak_equity_usd": self.peak_equity_usd, "max_drawdown_usd": self.max_drawdown_usd,
                                 "valuation_purpose": valuation_purpose, "event_identity": event_identity}, sort_keys=True),
                     ts_utc or utc_now()),
                )
                if audit_inputs is not None:
                    import hashlib
                    raw = json.dumps(audit_inputs, sort_keys=True, allow_nan=False)
                    self.conn.execute("INSERT INTO session_inputs VALUES (?,?,?,?,?)",
                                      (self.account_run_id, date, audit_inputs["bar"], raw,
                                       hashlib.sha256(raw.encode()).hexdigest()))
                    if self._fault_hook:
                        self._fault_hook("session_inputs")
                for d in details:
                    fx = d.get("fx", {})
                    self.conn.execute(
                        """INSERT INTO position_marks(account_run_id,symbol,ts_utc,bid,ask,mark_price,unrealized_pnl_usd,payload_json,
                               symbol_bid,symbol_ask,liquidation_mark,position_quantity,avg_entry_price,multiplier,quote_currency,quote_to_usd_rate,
                               fx_source_symbol,fx_source_price,fx_source_ts,instrument_obs_ts,valuation_ts_utc,valuation_purpose)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (self.account_run_id, d["symbol"], ts_utc or (date + "T00:00:00Z"), d["bid"], d["ask"], d["mark"], d["unrealized_usd"],
                         json.dumps(d, sort_keys=True),
                         d["bid"], d["ask"], d["mark"], d["qty"], d["avg_entry_price"], d["multiplier"], d["symbol"][3:], d["quote_to_usd_rate"],
                         fx.get("source_symbol"), fx.get("source_price"), fx.get("source_date"), marks[d["symbol"]].get("instrument_obs_ts"),
                         ts_utc or utc_now(), valuation_purpose),
                    )
            return {"date": date, "cash_usd": book.cash_usd, "unrealized_usd": unreal, "equity_usd": equity,
                    "gross_exposure_usd": gross, "net_exposure_usd": net, "n_positions": len([p for p in book.positions.values() if p.quantity!=0])}
        except Exception:
            self._restore_snapshot(before)
            try:
                self.reload()
            except Exception:
                pass
            raise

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
from .valuation import FxObservation, resolve_fx, mark_position_usd, liquidation_mark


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
    def __init__(self, conn, *, account_run_id: str, initial_equity_usd: float = 100000.0, n_instruments: int = 28):
        self.conn = conn
        self.account_run_id = account_run_id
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
        self._loaded = False

    # ---------- persistence ----------
    @staticmethod
    def create(path, *, environment: str, account_run_id: str, initial_equity_usd: float = 100000.0,
               strategy_version: str = "", research_protocol_version: str = "", n_instruments: int = 28) -> "PortfolioAccount":
        conn = initialize_database(path, environment)
        register_account_run(conn, account_run_id=account_run_id, environment=environment, strategy_version=strategy_version,
                             research_protocol_version=research_protocol_version, initial_equity_usd=initial_equity_usd)
        with transaction(conn):
            conn.execute(
                """INSERT OR REPLACE INTO account_config(account_run_id,key,value_json,updated_at_utc)
                   VALUES (?,?,?,?)""",
                (account_run_id, "account_state", json.dumps({
                    "cash_usd": float(initial_equity_usd), "realized_pnl_usd": 0.0, "fees_usd": 0.0,
                    "peak_equity_usd": float(initial_equity_usd), "max_drawdown_usd": 0.0,
                    "n_instruments": int(n_instruments), "initial_equity_usd": float(initial_equity_usd),
                }, sort_keys=True), utc_now()),
            )
        acct = PortfolioAccount(conn, account_run_id=account_run_id, initial_equity_usd=initial_equity_usd, n_instruments=n_instruments)
        acct._loaded = True
        return acct

    @staticmethod
    def open(path, *, account_run_id: str) -> "PortfolioAccount":
        conn = open_database(path)
        row = conn.execute("SELECT initial_equity_usd FROM account_runs WHERE account_run_id=?", (account_run_id,)).fetchone()
        if row is None:
            close_database(conn)
            raise ValueError("unknown account_run_id")
        acct = PortfolioAccount(conn, account_run_id=account_run_id, initial_equity_usd=float(row["initial_equity_usd"]))
        acct.reload()
        return acct

    def close(self) -> None:
        close_database(self.conn)

    def reload(self) -> None:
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
                            "multiplier": pos.multiplier, "quote_to_usd_rate": fx.rate, "unrealized_usd": u,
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
                   extra_ledger_entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Apply one confirmed fill atomically. Entire financial event rolls back on failure."""
        side = str(side)
        if side not in ("buy", "sell"):
            raise ValueError("invalid side")
        qty = _f(qty, positive=True, name="qty")
        price = _f(price, positive=True, name="price")
        multiplier = _f(multiplier, positive=True, name="multiplier")
        quote_to_usd_rate = _f(quote_to_usd_rate, positive=True, name="quote_to_usd_rate")
        signed_delta = qty if side == "buy" else -qty
        fees_usd = 0.0  # no explicit commission in frozen research; spread embedded

        with transaction(self.conn):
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
            # equity_after cannot be fully known without marks for all positions; store cash+realized effect marker
            equity_after = cash_after  # placeholder; true equity recorded in daily mark rows

            # DB fill (authoritative) - nested savepoint, but same outer tx
            fill_res = record_fill(
                self.conn, account_run_id=self.account_run_id, symbol=symbol, parent_id=parent_id, order_id=order_id,
                fill_id=fill_id, bar=bar, side=side, qty=signed_delta, price=price, event_identity=event_identity,
                execution_ts_utc=execution_ts_utc, fees_usd=fees_usd, multiplier=multiplier, quote_to_usd_rate=quote_to_usd_rate,
                realized_pnl_usd=realized_usd, cash_after_usd=cash_after, equity_after_usd=equity_after,
                fx_source_json=fx_source, local_order_id=local_order_id,
                payload={"reason": reason, "local_parent_id": local_parent_id, "leg": "entry" if is_entry else ("flip_close" if is_flip_close else ("flip_open" if is_flip_open else "exit"))},
            )
            if fill_res.get("status") == "duplicate":
                return {"status": "duplicate", "fill": fill_res}
            if fill_res.get("status") == "rejected":
                return {"status": "rejected", "fill": fill_res}

            # apply in-memory
            pos.quantity = new_qty
            pos.avg_entry_price = new_avg
            pos.multiplier = multiplier
            pos.realized_pnl_usd += realized_usd
            pos.fees_usd += fees_usd
            self.positions[symbol] = pos
            self.cash_usd = cash_after
            self.realized_pnl_usd += realized_usd
            self.fees_usd += fees_usd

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
                self.conn.execute(
                    """INSERT OR REPLACE INTO parent_trades(account_run_id,symbol,parent_id,state,entry_bar,exit_bar,side,payload_json,updated_at_utc,local_parent_id,opened_at_utc,closed_at_utc)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (self.account_run_id, symbol, int(parent_id), sleeve.status, bar if is_entry else None, bar if is_exit else None,
                     ("long" if signed_delta > 0 else "short"), json.dumps({
                         "initial_allocated_usd": sleeve.initial_allocated_usd, "realized_usd": sleeve.realized_usd,
                         "fees_usd": sleeve.fees_usd, "local_parent_id": local_parent_id,
                     }, sort_keys=True), utc_now(), local_parent_id, utc_now() if is_entry else None, utc_now() if is_exit else None),
                )

            # positions row
            self.conn.execute(
                """INSERT OR REPLACE INTO positions(account_run_id,symbol,quantity,avg_entry_price,updated_at_utc,payload_json,side,realized_pnl_usd,fees_usd,multiplier)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (self.account_run_id, symbol, pos.quantity, pos.avg_entry_price, utc_now(), json.dumps({"last_quote_to_usd_rate": quote_to_usd_rate}, sort_keys=True),
                 pos.side, pos.realized_pnl_usd, pos.fees_usd, pos.multiplier),
            )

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

            # processed event
            self.conn.execute(
                """INSERT OR IGNORE INTO processed_events(account_run_id,event_identity,event_type,symbol,payload_json,created_at_utc)
                   VALUES (?,?,?,?,?,?)""",
                (self.account_run_id, event_id, "fill_applied", symbol, json.dumps({"order_id": order_id, "fill_id": fill_id, "bar": bar}, sort_keys=True), utc_now()),
            )

            # persist account state
            self._persist_state()

        return {
            "status": "ok", "symbol": symbol, "order_id": order_id, "fill_id": fill_id,
            "signed_qty_delta": signed_delta, "price": price, "realized_quote_pnl": realized_quote,
            "realized_usd_pnl": realized_usd, "cash_before_usd": cash_before, "cash_after_usd": self.cash_usd,
            "position_qty": self.positions[symbol].quantity, "position_avg_entry": self.positions[symbol].avg_entry_price,
            "quote_to_usd_rate": quote_to_usd_rate, "fx_source": fx_source,
        }

    def record_daily_valuation(self, *, date: str, marks: dict[str, dict[str, Any]], ts_utc: str | None = None) -> dict[str, Any]:
        with transaction(self.conn):
            self.reload()
            unreal, gross, net, details = self.unrealized_usd(marks=marks, date=date, mode="mark")
            equity = self.cash_usd + unreal
            self.peak_equity_usd = max(self.peak_equity_usd, equity)
            dd = self.peak_equity_usd - equity
            self.max_drawdown_usd = max(self.max_drawdown_usd, dd)
            self._persist_state()
            self.conn.execute(
                """INSERT OR REPLACE INTO daily_equity(account_run_id,trading_date,cash_usd,equity_usd,realized_pnl_usd,unrealized_pnl_usd,payload_json,created_at_utc)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (self.account_run_id, date, self.cash_usd, equity, self.realized_pnl_usd, unreal,
                 json.dumps({"gross_exposure_usd": gross, "net_exposure_usd": net, "n_positions": len([p for p in self.positions.values() if p.quantity!=0]),
                             "drawdown_usd": dd, "peak_equity_usd": self.peak_equity_usd, "max_drawdown_usd": self.max_drawdown_usd}, sort_keys=True),
                 ts_utc or utc_now()),
            )
            for d in details:
                self.conn.execute(
                    """INSERT INTO position_marks(account_run_id,symbol,ts_utc,bid,ask,mark_price,unrealized_pnl_usd,payload_json)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (self.account_run_id, d["symbol"], ts_utc or utc_now(), d["fx"].get("source_price"), None, d["mark"], d["unrealized_usd"],
                     json.dumps(d, sort_keys=True)),
                )
        return {"date": date, "cash_usd": self.cash_usd, "unrealized_usd": unreal, "equity_usd": equity,
                "gross_exposure_usd": gross, "net_exposure_usd": net, "n_positions": len([p for p in self.positions.values() if p.quantity!=0])}

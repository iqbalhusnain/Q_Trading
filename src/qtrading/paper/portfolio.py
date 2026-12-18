"""Multi-instrument portfolio coordinator (3C.2B).

Connects StrategyCInstrument signal/state, PortfolioAccount USD accounting,
simulated execution confirmation, and SQLite persistence.

Strategy C determines trading intentions.
Portfolio determines USD allocations.
Simulated execution confirms fills.
PortfolioAccount is the authoritative financial source.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .account import PortfolioAccount, Position, Sleeve
from .database import transaction, utc_now, ensure_instrument, stage_order
from .order_manager import account_order_id
from .strategy_c import StrategyCInstrument
from .valuation import quote_currency, fx_source_for_symbol, rate_from_source, liquidation_mark, mark_position_usd


@dataclass
class PendingAction:
    symbol: str
    action: str  # entry|exit|flip_close|flip_open
    side: str    # buy|sell
    parent_id: int | None
    local_order_id: str
    reason: str = ""
    bar: int | None = None
    execution_ts_utc: str | None = None
    bid: float | None = None
    ask: float | None = None
    price: float | None = None  # execution price (bid/ask side)
    is_entry: bool = False
    is_exit: bool = False
    is_flip_close: bool = False
    is_flip_open: bool = False
    local_parent_id: int | None = None


class PortfolioCoordinator:
    def __init__(self, account: PortfolioAccount, *, instruments: list[str] | None = None):
        self.account = account
        self.instruments: dict[str, StrategyCInstrument] = {}
        self.pending: list[PendingAction] = []
        self.fill_log: list[dict[str, Any]] = []
        self._bar_counter: dict[str, int] = {}
        if instruments:
            for sym in instruments:
                self.add_instrument(sym)

    def add_instrument(self, symbol: str) -> StrategyCInstrument:
        inst = StrategyCInstrument(symbol=symbol, account_run_id=self.account.account_run_id)
        self.instruments[symbol] = inst
        self._bar_counter.setdefault(symbol, -1)
        ensure_instrument(self.account.conn, account_run_id=self.account.account_run_id, symbol=symbol)
        return inst

    # ---------- event ingestion ----------
    def on_completed_bar(self, symbol: str, bar: dict[str, Any]) -> dict[str, Any]:
        inst = self._require(symbol)
        res = inst.on_bar_close(bar)
        self.persist_strategy_states()
        return res

    def on_open(self, symbol: str, bar: dict[str, Any]) -> dict[str, Any]:
        """Process session open using canonical Strategy C state/pending_actions.

        bar must include: bar(int), bid, ask, ts_utc (or date). open is optional.
        Produces pending execution actions; no internal engine execution.
        """
        inst = self._require(symbol)
        st = inst.st
        sym = symbol
        bar_n = int(bar["bar"])
        ts = str(bar.get("ts_utc") or bar.get("date") or "")
        bid = float(bar["bid"]) if bar.get("bid") is not None else float(bar["open"])
        ask = float(bar["ask"]) if bar.get("ask") is not None else float(bar["open"])
        out = {"symbol": sym, "bar": bar_n, "actions": []}

        def _side_to_order(side_name: str) -> tuple[str, float]:
            s = str(side_name).lower()
            if s == "long":
                return "buy", ask
            if s == "short":
                return "sell", bid
            raise ValueError(f"invalid side: {side_name}")

        # Scheduled exit takes precedence over flip on same bar (canonical behavior)
        if st.state in ("REVERSAL", "MOMENTUM", "PENDING_FLIP") and st.scheduled_exit_bar == bar_n:
            side = "sell" if st.position_side == "long" else "buy"
            px = bid if side == "sell" else ask
            parent = st.current_parent_id
            self.pending.append(PendingAction(symbol=sym, action="exit", side=side, parent_id=parent,
                local_order_id=f"P{parent}-X", reason="scheduled_exit", bar=bar_n, execution_ts_utc=ts,
                bid=bid, ask=ask, price=px, is_exit=True, local_parent_id=parent))
            # clear flip pending actions for this parent on exit bar
            st.pending_actions = [a for a in st.pending_actions if not (int(a.get("parent_id", -1)) == int(parent) and a.get("action") in ("flip_close","flip_open","flip"))]
            out["actions"].append("exit")
            # allow fresh same-open entry after scheduled exit (canonical entry_after_exit)
            acts = [a for a in st.pending_actions if a.get("action") == "entry_after_exit" and int(a.get("due_bar", -1)) == bar_n]
            for act in acts:
                side, px = _side_to_order(act.get("side"))
                parent2 = act.get("parent_id")
                self.pending.append(PendingAction(symbol=sym, action="entry", side=side, parent_id=parent2,
                    local_order_id=f"P{parent2}-E", reason=act.get("reason","fresh_signal_after_scheduled_exit"), bar=bar_n, execution_ts_utc=ts,
                    bid=bid, ask=ask, price=px, is_entry=True, local_parent_id=parent2))
                out["actions"].append("entry")
            if acts:
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "entry_after_exit" and int(a.get("due_bar", -1)) == bar_n)]
            return out

        # Flip close+open (canonical: PENDING_FLIP + pending action flip due this bar)
        if st.state == "PENDING_FLIP":
            acts = [a for a in st.pending_actions if a.get("action") == "flip" and int(a.get("due_bar", -1)) == bar_n]
            if acts:
                act = acts[0]
                parent = act.get("parent_id", st.current_parent_id)
                # close reversal
                side_close = "sell" if st.position_side == "long" else "buy"
                px_close = bid if side_close == "sell" else ask
                self.pending.append(PendingAction(symbol=sym, action="flip_close", side=side_close, parent_id=parent,
                    local_order_id=f"P{parent}-FC", reason="flip_close", bar=bar_n, execution_ts_utc=ts,
                    bid=bid, ask=ask, price=px_close, is_flip_close=True, local_parent_id=parent))
                # open momentum in opposite direction (canonical action may carry side)
                mom_side = act.get("side") or ("short" if st.position_side == "long" else "long")
                side_open, px_open = _side_to_order(mom_side)
                self.pending.append(PendingAction(symbol=sym, action="flip_open", side=side_open, parent_id=parent,
                    local_order_id=f"P{parent}-MO", reason="flip_momentum_open", bar=bar_n, execution_ts_utc=ts,
                    bid=bid, ask=ask, price=px_open, is_flip_open=True, local_parent_id=parent))
                st.pending_actions = [a for a in st.pending_actions if not (int(a.get("parent_id", -1)) == int(parent) and a.get("action") in ("flip_close","flip_open","flip"))]
                out["actions"].append("flip")
                return out

        # Fresh entry actions (canonical: PENDING_ENTRY)
        if st.state in ("FLAT", "PENDING_ENTRY"):
            acts = [a for a in st.pending_actions if a.get("action") in ("entry","entry_after_exit") and int(a.get("due_bar", -1)) == bar_n]
            for act in acts:
                side, px = _side_to_order(act.get("side"))
                parent = act.get("parent_id")
                local = f"P{parent}-E"
                self.pending.append(PendingAction(symbol=sym, action="entry", side=side, parent_id=parent,
                    local_order_id=local, reason=act.get("reason","entry"), bar=bar_n, execution_ts_utc=ts,
                    bid=bid, ask=ask, price=px, is_entry=True, local_parent_id=parent))
                out["actions"].append("entry")
            if acts:
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") in ("entry","entry_after_exit") and int(a.get("due_bar", -1)) == bar_n)]
        return out

    # ---------- execution ----------
    def process_pending(self, *, ts_utc: str, fx_quotes: dict[str, float] | None = None,
                        market_marks: dict[str, dict[str, Any]] | None = None,
                        fx_sources: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Execute all pending actions in deterministic order.

        fx_quotes: symbol -> quote_to_usd_rate for execution (decision). USD symbols can be omitted.
        market_marks: symbol -> {bid,ask,quote_to_usd_rate,...} for valuation of other positions.
        fx_sources: symbol -> fx_source dict.
        """
        fx_quotes = fx_quotes or {}
        market_marks = market_marks or {}
        fx_sources = fx_sources or {}
        # deterministic order: liquidations/flip_close first, then flip_open, then entries; by symbol
        def key(a: PendingAction):
            rank = 0 if (a.is_exit or a.is_flip_close) else (1 if a.is_flip_open else 2)
            return (rank, a.symbol, a.local_order_id)
        actions = sorted(self.pending, key=key)
        self.pending = []

        # common equity snapshot for fresh entries (before any entry this batch)
        # compute after exits/flip_closes but before entries: do in two phases
        results = []
        exits = [a for a in actions if a.is_exit or a.is_flip_close]
        opens = [a for a in actions if a.is_entry or a.is_flip_open]

        # phase 1: exits/closes
        failed_flip_close: set[tuple[str, int | None]] = set()
        for a in exits:
            res = self._execute_action(a, ts_utc=ts_utc, fx_quotes=fx_quotes, market_marks=market_marks, fx_sources=fx_sources, equity_snapshot=None)
            results.append(res)
            if a.is_flip_close and res.get("status") != "ok":
                failed_flip_close.add((a.symbol, a.parent_id))
                # revert strategy state to pre-flip-close canonical position if we marked pending flip
                inst = self.instruments.get(a.symbol)
                if inst is not None and inst.st.state == "PENDING_FLIP":
                    # cannot safely guess side; leave as-is but block momentum open
                    pass

        # refresh marks after exits for equity snapshot
        equity_snapshot = self._equity_snapshot(ts_utc=ts_utc, market_marks=market_marks, fx_quotes=fx_quotes)
        remaining_gross_capacity = max(0.0, 1.0 * equity_snapshot - self._gross_exposure_usd(market_marks=market_marks, fx_quotes=fx_quotes))

        # phase 2: opens (momentum then fresh? momentum uses sleeve; fresh uses snapshot)
        # momentum opens first (they are flips), then entries
        opens_sorted = sorted(opens, key=lambda a: (0 if a.is_flip_open else 1, a.symbol, a.local_order_id))
        for a in opens_sorted:
            if a.is_flip_open and (a.symbol, a.parent_id) in failed_flip_close:
                results.append({"status": "rejected", "reason": "flip_close_failed", "symbol": a.symbol, "action": a.action, "parent_id": a.parent_id})
                self._record_incident(a, "flip_close_failed", expected="confirmed_flip_close", received="failed_flip_close")
                continue
            if a.is_entry:
                # fresh entry allocation
                target_usd = equity_snapshot / 28.0
                # apply gross cap incrementally
                if target_usd > remaining_gross_capacity:
                    target_usd = max(0.0, remaining_gross_capacity)
                if target_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "gross_exposure_cap", "symbol": a.symbol, "action": a.action})
                    self._record_incident(a, "gross_exposure_cap", expected={"target_usd": equity_snapshot/28.0}, received={"remaining_gross_capacity": remaining_gross_capacity})
                    continue
                a._target_usd = target_usd  # type: ignore[attr-defined]
            elif a.is_flip_open:
                # momentum uses confirmed sleeve value
                sleeve = self.account.sleeves.get((a.symbol, int(a.parent_id)))
                realized = sleeve.realized_usd if sleeve else 0.0
                # original allocated is 1/28 of equity at original entry time; store on sleeve
                orig = sleeve.initial_allocated_usd if sleeve else (equity_snapshot / 28.0)
                sleeve_usd = orig + realized
                if sleeve_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "nonpositive_sleeve", "symbol": a.symbol, "action": a.action})
                    continue
                if sleeve_usd > remaining_gross_capacity:
                    sleeve_usd = max(0.0, remaining_gross_capacity)
                if sleeve_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "gross_exposure_cap", "symbol": a.symbol, "action": a.action})
                    continue
                a._target_usd = sleeve_usd  # type: ignore[attr-defined]
            res = self._execute_action(a, ts_utc=ts_utc, fx_quotes=fx_quotes, market_marks=market_marks, fx_sources=fx_sources, equity_snapshot=equity_snapshot)
            results.append(res)
            if res.get("status") == "ok":
                # reduce remaining capacity by notional
                px = float(a.price)
                qty = abs(float(res.get("position_qty_after", 0.0))) if False else float(res.get("qty", 0.0))
                mult = 100.0 if a.symbol.upper() == "XAUUSD" else 1.0
                rate = self._fx_rate(a.symbol, fx_quotes)
                remaining_gross_capacity = max(0.0, remaining_gross_capacity - qty * px * mult * rate)
        self.persist_strategy_states()
        return results

    def _execute_action(self, a: PendingAction, *, ts_utc: str, fx_quotes: dict[str, float], market_marks: dict[str, dict[str, Any]], fx_sources: dict[str, dict[str, Any]], equity_snapshot: float | None) -> dict[str, Any]:
        sym = a.symbol
        mult = 100.0 if sym.upper() == "XAUUSD" else 1.0
        rate = self._fx_rate(sym, fx_quotes)
        if sym.upper().endswith('USD'):
            fx_source = fx_sources.get(sym) or {"source_symbol": 'USD', "source_date": (ts_utc[:10] if ts_utc else None), "source_price": 1.0, "direction": "identity"}
        else:
            fx_source = fx_sources.get(sym)
            if fx_source is None:
                return {"status": "rejected", "reason": "missing_fx_source", "symbol": sym, "action": a.action}
        # do not fabricate timestamps/prices; validation will reject missing/invalid

        qty = None
        if a.is_exit or a.is_flip_close:
            pos = self.account.positions.get(sym)
            qty = abs(pos.quantity) if pos else 0.0
            if qty <= 0:
                return {"status": "rejected", "reason": "no_position", "symbol": sym, "action": a.action}
        else:
            target_usd = getattr(a, '_target_usd', (equity_snapshot or self.account.cash_usd) / 28.0)
            px = float(a.price)
            qty = target_usd / (px * mult * rate)
            if qty <= 0:
                return {"status": "rejected", "reason": "nonpositive_qty", "symbol": sym, "action": a.action}

        order_id = account_order_id(sym, a.local_order_id)
        # stage order
        ensure_instrument(self.account.conn, account_run_id=self.account.account_run_id, symbol=sym, contract_multiplier=mult)
        try:
            stage_order(self.account.conn, account_run_id=self.account.account_run_id, order_id=order_id, symbol=sym,
                        side=a.side, qty=qty, bar=a.bar, parent_id=a.parent_id, action=a.action, status='PENDING')
        except Exception:
            pass  # may already exist (idempotent replay)

        fill_id = f"F|{order_id}|{a.bar}"
        event_id = f"E|{order_id}|{fill_id}"
        # build valuation marks including current symbol? not needed
        marks = self._marks_for_valuation(execution_sym=sym, bid=a.bid, ask=a.ask, fx_quotes=fx_quotes, market_marks=market_marks, ts_utc=ts_utc)
        res = self.account.apply_fill(symbol=sym, parent_id=a.parent_id, local_parent_id=a.local_parent_id,
                                      order_id=order_id, local_order_id=a.local_order_id, fill_id=fill_id,
                                      bar=a.bar, execution_ts_utc=ts_utc, side=a.side, qty=qty, price=float(a.price),
                                      multiplier=mult, quote_to_usd_rate=rate, fx_source=fx_source,
                                      event_identity=event_id, reason=a.reason,
                                      is_entry=a.is_entry, is_exit=a.is_exit, is_flip_close=a.is_flip_close, is_flip_open=a.is_flip_open,
                                      initial_allocated_usd=getattr(a, '_target_usd', None) if a.is_entry else None,
                                      bid=a.bid, ask=a.ask, valuation_marks=marks, valuation_date=(ts_utc[:10] if ts_utc else None))
        if res.get("status") == "ok":
            self._apply_strategy_state(a, qty=qty, price=float(a.price), rate=rate)
            rec = {"status": "ok", "symbol": sym, "action": a.action, "order_id": order_id, "fill_id": fill_id,
                   "qty": qty, "price": float(a.price), "side": a.side, "quote_to_usd_rate": rate,
                   "realized_usd_pnl": res.get("realized_usd_pnl"), "cash_after_usd": res.get("cash_after_usd"),
                   "equity_after_usd": res.get("equity_after_usd"), "parent_id": a.parent_id, "ts_utc": ts_utc}
            self.fill_log.append(rec)
            return rec
        return {"status": res.get("status"), "symbol": sym, "action": a.action, "order_id": order_id, "detail": res}

    def _apply_strategy_state(self, a: PendingAction, *, qty: float, price: float, rate: float) -> None:
        inst = self.instruments.get(a.symbol)
        if inst is None:
            return
        st = inst.st
        from .indicators import HOLD_BARS
        if a.is_entry:
            # canonical: entry scheduled by on_bar_close/on_session_open; scheduled_exit_bar already set
            st.state = "REVERSAL"
            st.position_side = "long" if a.side == "buy" else "short"
            st.position_qty = float(qty) if a.side == "buy" else -float(qty)
            st.current_parent_id = a.parent_id
            st.entry_bar = a.bar
            st.entry_timestamp = a.execution_ts_utc
            st.actual_entry_price = float(price)
            st.last_fill_bar = a.bar
            st.last_fill_price = float(price)
            # If scheduled_exit_bar missing (should not happen for canonical flow), set canonical formula
            if st.scheduled_exit_bar is None and a.bar is not None:
                # entry at bar i means signal was at i-1 => scheduled exit i + HOLD_BARS? canonical sets i+1+HOLD_BARS at signal bar
                # safest: entry_bar + HOLD_BARS
                st.scheduled_exit_bar = int(a.bar) + HOLD_BARS
            if st.scheduled_exit_bar is not None and a.bar is not None:
                st.remaining_holding_bars = max(0, int(st.scheduled_exit_bar) - int(a.bar))
        elif a.is_exit:
            st.state = "FLAT"
            st.position_side = None
            st.position_qty = 0.0
            st.actual_entry_price = None
            st.entry_bar = None
            st.entry_timestamp = None
            st.last_fill_bar = a.bar
            st.last_fill_price = float(price)
            # keep current_parent_id? canonical closes parent; clear active position refs
            st.current_parent_id = None
            st.scheduled_exit_bar = None
            st.remaining_holding_bars = None
            st.flip_decision_bar = None
            st.flip_execution_bar = None
        elif a.is_flip_close:
            # reversal closed, momentum pending open same bar; keep scheduled_exit_bar
            st.state = "PENDING_FLIP"
            st.position_side = None
            st.position_qty = 0.0
            st.last_fill_bar = a.bar
            st.last_fill_price = float(price)
            # remaining_holding_bars preserved relative to original schedule
            if st.scheduled_exit_bar is not None and a.bar is not None:
                st.remaining_holding_bars = max(0, int(st.scheduled_exit_bar) - int(a.bar))
        elif a.is_flip_open:
            st.state = "MOMENTUM"
            st.position_side = "long" if a.side == "buy" else "short"
            st.position_qty = float(qty) if a.side == "buy" else -float(qty)
            st.entry_bar = a.bar
            st.entry_timestamp = a.execution_ts_utc
            st.actual_entry_price = float(price)
            st.last_fill_bar = a.bar
            st.last_fill_price = float(price)
            st.flip_decision_bar = st.flip_decision_bar
            st.flip_execution_bar = None
            # keep original scheduled_exit_bar unchanged (frozen)
            if st.scheduled_exit_bar is not None and a.bar is not None:
                st.remaining_holding_bars = max(0, int(st.scheduled_exit_bar) - int(a.bar))

    # ---------- valuation / helpers ----------
    def _fx_rate(self, symbol: str, fx_quotes: dict[str, float]) -> float:
        if symbol.upper().endswith('USD'):
            return 1.0
        if symbol in fx_quotes:
            return float(fx_quotes[symbol])
        raise ValueError(f"missing fx quote for {symbol}")

    def _marks_for_valuation(self, *, execution_sym: str, bid: float | None, ask: float | None, fx_quotes: dict[str, float], market_marks: dict[str, dict[str, Any]], ts_utc: str) -> dict[str, dict[str, Any]]:
        marks: dict[str, dict[str, Any]] = {}
        for sym, pos in self.account.positions.items():
            if abs(pos.quantity) == 0 or sym == execution_sym:
                continue
            m = dict(market_marks.get(sym) or {})
            if 'quote_to_usd_rate' not in m and sym in fx_quotes:
                m['quote_to_usd_rate'] = fx_quotes[sym]
            # do not fabricate FX timestamps; require caller to provide valid observation
            if 'bid' not in m or 'ask' not in m:
                # cannot value
                continue
            marks[sym] = m
        return marks

    def _equity_snapshot(self, *, ts_utc: str, market_marks: dict[str, dict[str, Any]], fx_quotes: dict[str, float]) -> float:
        unreal = 0.0
        for sym, pos in self.account.positions.items():
            if abs(pos.quantity) == 0:
                continue
            m = market_marks.get(sym) or {}
            bid = m.get('bid'); ask = m.get('ask')
            if bid is None or ask is None:
                continue
            mark = liquidation_mark(signed_qty=pos.quantity, bid=float(bid), ask=float(ask))
            rate = self._fx_rate(sym, fx_quotes) if (sym in fx_quotes or sym.upper().endswith('USD')) else m.get('quote_to_usd_rate')
            if rate is None:
                continue
            unreal += mark_position_usd(signed_qty=pos.quantity, avg_entry_price=pos.avg_entry_price, mark_price=mark, multiplier=pos.multiplier, quote_to_usd_rate=float(rate))
        return float(self.account.cash_usd + unreal)

    def _gross_exposure_usd(self, *, market_marks: dict[str, dict[str, Any]], fx_quotes: dict[str, float]) -> float:
        gross = 0.0
        for sym, pos in self.account.positions.items():
            if abs(pos.quantity) == 0:
                continue
            m = market_marks.get(sym) or {}
            bid = m.get('bid'); ask = m.get('ask')
            px = None
            if bid is not None and ask is not None:
                px = liquidation_mark(signed_qty=pos.quantity, bid=float(bid), ask=float(ask))
            else:
                px = pos.avg_entry_price
            rate = self._fx_rate(sym, fx_quotes) if (sym in fx_quotes or sym.upper().endswith('USD')) else m.get('quote_to_usd_rate', 1.0)
            gross += abs(pos.quantity) * float(px) * float(pos.multiplier) * float(rate)
        return gross

    def record_daily_valuation(self, *, date: str, marks: dict[str, dict[str, Any]], ts_utc: str | None = None) -> dict[str, Any]:
        return self.account.record_daily_valuation(date=date, marks=marks, ts_utc=ts_utc)

    def persist_strategy_states(self) -> None:
        from .database import transaction, utc_now
        with transaction(self.account.conn):
            for sym, inst in self.instruments.items():
                self.account.conn.execute(
                    """INSERT OR REPLACE INTO strategy_states(account_run_id,symbol,bar_index,state_json,updated_at_utc)
                       VALUES (?,?,?,?,?)""",
                    (self.account.account_run_id, sym, int(inst.st.last_processed_completed_bar),
                     json.dumps(inst.get_state(), sort_keys=True), utc_now()),
                )

    def restore(self) -> None:
        self.account.reload()
        rows = self.account.conn.execute(
            "SELECT symbol,state_json FROM strategy_states WHERE account_run_id=?",
            (self.account.account_run_id,),
        ).fetchall()
        for r in rows:
            sym = r["symbol"]
            if sym not in self.instruments:
                self.add_instrument(sym)
            payload = json.loads(r["state_json"])
            self.instruments[sym].restore_state(payload)

    def state_snapshot(self) -> dict[str, Any]:
        return {
            "account_run_id": self.account.account_run_id,
            "cash_usd": self.account.cash_usd,
            "positions": {k: vars(v) for k, v in self.account.positions.items()},
            "sleeves": {f"{k[0]}|{k[1]}": vars(v) for k, v in self.account.sleeves.items()},
            "instruments": {s: inst.st.to_dict() for s, inst in self.instruments.items()},
        }

    def _require(self, symbol: str) -> StrategyCInstrument:
        if symbol not in self.instruments:
            raise KeyError(f"unknown instrument {symbol}")
        return self.instruments[symbol]

    def _record_incident(self, a: PendingAction, category: str, *, expected=None, received=None):
        from .database import record_incident
        record_incident(self.account.conn, account_run_id=self.account.account_run_id, event_identity=f"coord|{a.symbol}|{a.local_order_id}|{a.bar}",
                        symbol=a.symbol, order_id=account_order_id(a.symbol, a.local_order_id), fill_id=None,
                        category=category, expected=expected, received=received, resolution_status="rejected", dedupe=True)

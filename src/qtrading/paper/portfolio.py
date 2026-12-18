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
        return res

    def on_open(self, symbol: str, bar: dict[str, Any]) -> dict[str, Any]:
        """Process session open: produce pending actions from strategy state.

        bar must include: bar(int), open,bid,ask,ts_utc and optional spread.
        This coordinator executes actions against PortfolioAccount (not the instrument's internal engine).
        """
        inst = self._require(symbol)
        sym = symbol
        st = inst.st
        bar_n = int(bar["bar"])
        ts = str(bar.get("ts_utc") or bar.get("date") or "")
        bid = float(bar["bid"]) if bar.get("bid") is not None else float(bar["open"])
        ask = float(bar["ask"]) if bar.get("ask") is not None else float(bar["open"])
        out = {"symbol": sym, "bar": bar_n, "actions": []}

        # scheduled exit
        if st.pos == "FLAT" and st.pending_open_action and int(st.pending_open_action.get("execution_bar", -1)) == bar_n:
            pa = st.pending_open_action
            side = "buy" if pa["side"] == "long" else "sell"
            px = ask if side == "buy" else bid
            self.pending.append(PendingAction(symbol=sym, action="entry", side=side, parent_id=pa["parent_id"],
                local_order_id=f"P{pa['parent_id']}-E", reason="scheduled_entry", bar=bar_n, execution_ts_utc=ts,
                bid=bid, ask=ask, price=px, is_entry=True, local_parent_id=pa["parent_id"]))
            out["actions"].append("entry")
            # clear pending_open_action now; will be confirmed on fill
            st.pending_open_action = None

        if st.pos != "FLAT" and st.scheduled_exit_bar is not None and bar_n == int(st.scheduled_exit_bar) and not st.flip_active:
            side = "sell" if st.pos == "LONG" else "buy"
            px = bid if side == "sell" else ask
            self.pending.append(PendingAction(symbol=sym, action="exit", side=side, parent_id=st.current_parent_id,
                local_order_id=f"P{st.current_parent_id}-X", reason="scheduled_exit", bar=bar_n, execution_ts_utc=ts,
                bid=bid, ask=ask, price=px, is_exit=True, local_parent_id=st.current_parent_id))
            out["actions"].append("exit")

        # flip
        if st.pos != "FLAT" and st.flip_active and st.flip_execution_bar == bar_n:
            # close
            side_close = "sell" if st.pos == "LONG" else "buy"
            px_close = bid if side_close == "sell" else ask
            self.pending.append(PendingAction(symbol=sym, action="flip_close", side=side_close, parent_id=st.current_parent_id,
                local_order_id=f"P{st.current_parent_id}-FC", reason="flip_close", bar=bar_n, execution_ts_utc=ts,
                bid=bid, ask=ask, price=px_close, is_flip_close=True, local_parent_id=st.current_parent_id))
            # open momentum
            side_open = "buy" if st.flip_direction == "long" else "sell"
            px_open = ask if side_open == "buy" else bid
            self.pending.append(PendingAction(symbol=sym, action="flip_open", side=side_open, parent_id=st.current_parent_id,
                local_order_id=f"P{st.current_parent_id}-MO", reason="flip_momentum_open", bar=bar_n, execution_ts_utc=ts,
                bid=bid, ask=ask, price=px_open, is_flip_open=True, local_parent_id=st.current_parent_id))
            out["actions"].append("flip")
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
        for a in exits:
            results.append(self._execute_action(a, ts_utc=ts_utc, fx_quotes=fx_quotes, market_marks=market_marks, fx_sources=fx_sources, equity_snapshot=None))

        # refresh marks after exits for equity snapshot
        equity_snapshot = self._equity_snapshot(ts_utc=ts_utc, market_marks=market_marks, fx_quotes=fx_quotes)
        remaining_gross_capacity = max(0.0, 1.0 * equity_snapshot - self._gross_exposure_usd(market_marks=market_marks, fx_quotes=fx_quotes))

        # phase 2: opens (momentum then fresh? momentum uses sleeve; fresh uses snapshot)
        # momentum opens first (they are flips), then entries
        opens_sorted = sorted(opens, key=lambda a: (0 if a.is_flip_open else 1, a.symbol, a.local_order_id))
        for a in opens_sorted:
            if a.is_entry:
                # fresh entry allocation
                target_usd = equity_snapshot / 28.0
                # apply gross cap incrementally
                if target_usd > remaining_gross_capacity:
                    target_usd = max(0.0, remaining_gross_capacity)
                if target_usd <= 0:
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
                if sleeve_usd <= 0:
                    results.append({"status": "rejected", "reason": "nonpositive_sleeve", "symbol": a.symbol, "action": a.action})
                    continue
                if sleeve_usd > remaining_gross_capacity:
                    sleeve_usd = max(0.0, remaining_gross_capacity)
                if sleeve_usd <= 0:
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
        return results

    def _execute_action(self, a: PendingAction, *, ts_utc: str, fx_quotes: dict[str, float], market_marks: dict[str, dict[str, Any]], fx_sources: dict[str, dict[str, Any]], equity_snapshot: float | None) -> dict[str, Any]:
        sym = a.symbol
        mult = 100.0 if sym.upper() == "XAUUSD" else 1.0
        rate = self._fx_rate(sym, fx_quotes)
        fx_source = fx_sources.get(sym) or {"source_symbol": sym if not sym.upper().endswith('USD') else 'USD', "source_ts": ts_utc, "source_price": (1.0/rate if not sym.upper().endswith('USD') else 1.0), "direction": ("identity" if sym.upper().endswith('USD') else fx_source_for_symbol(sym)[1]), "mode": "decision"}
        # ensure source_ts present
        if 'source_ts' not in fx_source and 'source_date' not in fx_source:
            fx_source = dict(fx_source)
            fx_source['source_ts'] = ts_utc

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
        if a.is_entry:
            st.pos = "LONG" if a.side == "buy" else "SHORT"
            st.current_parent_id = a.parent_id
            st.entry_bar = a.bar
            st.entry_price = price
            st.entry_qty = qty
            # schedule exit at entry_bar + HOLD_BARS (frozen) - the signal already set this
            if st.scheduled_exit_bar is None:
                st.scheduled_exit_bar = (a.bar or 0) + 2  # HOLD_BARS default 2
        elif a.is_exit:
            st.pos = "FLAT"
            st.current_parent_id = None
            st.entry_bar = None
            st.entry_price = None
            st.entry_qty = None
            st.scheduled_exit_bar = None
            st.flip_active = False
            st.flip_direction = None
            st.flip_execution_bar = None
        elif a.is_flip_close:
            # record realized in sleeve already done by account
            st.pos = "FLAT"
        elif a.is_flip_open:
            st.pos = "LONG" if a.side == "buy" else "SHORT"
            st.entry_bar = a.bar
            st.entry_price = price
            st.entry_qty = qty
            st.flip_active = False
            st.flip_direction = None
            st.flip_execution_bar = None
            # keep scheduled_exit_bar unchanged (frozen)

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
            if 'source_ts' not in m and 'source_date' not in m:
                m['source_ts'] = ts_utc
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

    def restore(self) -> None:
        self.account.reload()
        # strategy states are restored separately by caller if persisted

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

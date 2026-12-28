"""Multi-instrument portfolio coordinator (3C.2B).

Connects StrategyCInstrument signal/state, PortfolioAccount USD accounting,
simulated execution confirmation, and SQLite persistence.

Strategy C determines trading intentions.
Portfolio determines USD allocations.
Simulated execution confirms fills.
PortfolioAccount is the authoritative financial source.
"""
from __future__ import annotations

import sqlite3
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
    execution_ts_utc: str | None = None  # canonical UTC execution event timestamp
    quote_ts_utc: str | None = None      # separate quote observation timestamp (UTC)
    event_ts_utc: str | None = None      # execution event timestamp (UTC)
    bid: float | None = None
    ask: float | None = None
    price: float | None = None  # execution price (bid/ask side)
    is_entry: bool = False
    is_exit: bool = False
    is_flip_close: bool = False
    is_flip_open: bool = False
    local_parent_id: int | None = None
    open_event_key: tuple[Any, ...] | None = None


class PortfolioCoordinator:
    def __init__(self, account: PortfolioAccount, *, instruments: list[str] | None = None):
        self.account = account
        self.historical_sessions = False
        self.instruments: dict[str, StrategyCInstrument] = {}
        self.pending: list[PendingAction] = []
        self.fill_log: list[dict[str, Any]] = []
        self._bar_counter: dict[str, int] = {}
        # Idempotency for duplicate delivery of the same session-open quote event.
        self._seen_open_events: set[tuple[Any, ...]] = set()
        # Causal freshness policy relative to the execution event timestamp (not wall clock).
        # None disables the corresponding staleness bound; configured values are seconds.
        self.max_quote_staleness_sec: float | None = None
        self.max_mark_staleness_sec: float | None = None
        if instruments:
            for sym in instruments:
                self.add_instrument(sym)

    def add_instrument(self, symbol: str) -> StrategyCInstrument:
        inst = StrategyCInstrument(symbol=symbol, account_run_id=self.account.account_run_id)
        self.instruments[symbol] = inst
        self._bar_counter.setdefault(symbol, -1)
        ensure_instrument(self.account.conn, account_run_id=self.account.account_run_id, symbol=symbol,
                          contract_multiplier=100.0 if symbol.upper() == "XAUUSD" else 1.0)
        return inst

    # ---------- event ingestion ----------
    def on_completed_bar(self, symbol: str, bar: dict[str, Any]) -> dict[str, Any]:
        inst = self._require(symbol)
        res = inst.on_bar_close(bar)
        self.persist_strategy_states()
        return res

    @staticmethod
    def _normalize_ts_utc(value: Any, field: str) -> "datetime":
        """Normalize timezone-aware ISO timestamp (or YYYY-MM-DD date) to UTC.

        Naive datetimes are rejected as ambiguous; malformed/missing raise ValueError.
        """
        from .valuation import parse_ts_utc
        if value is None:
            raise ValueError(f"missing {field}")
        s = str(value).strip()
        if not s:
            raise ValueError(f"missing {field}")
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            from datetime import date as _date
            _date.fromisoformat(s)  # validate date-only
            s = s + "T00:00:00Z"
        return parse_ts_utc(s, field=field)

    def _check_quote_causality(self, *, event_raw: Any, quote_raw: Any, bar: dict[str, Any],
                               category_prefix: str = "") -> tuple[str | None, str | None, str | None]:
        """Validate quote observation against the actual execution event time.

        Returns (reason, event_ts_iso, quote_ts_iso). Never uses wall clock.
        """
        try:
            ets = self._normalize_ts_utc(event_raw, "execution_ts_utc")
        except Exception:
            return "missing_execution_timestamp", None, None
        if quote_raw is None or not str(quote_raw).strip():
            return "missing_quote_timestamp", ets.isoformat(), None
        try:
            qts = self._normalize_ts_utc(quote_raw, "quote_ts_utc")
        except Exception:
            return "malformed_quote_timestamp", ets.isoformat(), None
        if qts > ets:
            return "future_quote_timestamp", ets.isoformat(), qts.isoformat()
        max_stale_sec = getattr(self, "max_quote_staleness_sec", None)
        if max_stale_sec is not None and (ets - qts).total_seconds() > float(max_stale_sec):
            return "stale_quote", ets.isoformat(), qts.isoformat()
        return None, ets.isoformat(), qts.isoformat()

    def on_open(self, symbol: str, bar: dict[str, Any], *, event_ts_utc: Any = None) -> dict[str, Any]:
        """Process session open using canonical Strategy C state/pending_actions.

        bar must include: bar(int), bid, ask, ts_utc (execution event timestamp),
        quote_ts_utc (independent quote observation timestamp). open is optional.
        Quote availability is validated against the execution event timestamp only;
        wall-clock time plays no role. Produces pending execution actions; no fills.
        """
        if not self.historical_sessions:
            from .recovery import check_quarantine
            check_quarantine(self.account.conn, self.account.account_run_id)
        inst = self._require(symbol)
        st = inst.st
        sym = symbol
        bar_n = int(bar["bar"])
        event_raw = event_ts_utc if event_ts_utc is not None else bar.get("ts_utc")
        quote_raw = bar.get("quote_ts_utc") or bar.get("quote_observation_ts_utc") or bar.get("observation_ts_utc")
        out = {"symbol": sym, "bar": bar_n, "actions": []}

        # Require explicit valid bid/ask (no fabrication from open).
        raw_bid = bar.get("bid")
        raw_ask = bar.get("ask")
        quote_invalid_reason = None
        if raw_bid is None or raw_ask is None:
            quote_invalid_reason = "missing_bid_ask"
        else:
            try:
                bid = float(raw_bid)
                ask = float(raw_ask)
            except Exception:
                bid = ask = float('nan')
            if quote_invalid_reason is None:
                import math as _math
                if not _math.isfinite(bid) or not _math.isfinite(ask):
                    quote_invalid_reason = "nonfinite_quote"
                elif bid <= 0 or ask <= 0:
                    quote_invalid_reason = "nonpositive_quote"
                elif ask < bid:
                    quote_invalid_reason = "crossed_quote"

        causality_reason, ts, quote_ts = self._check_quote_causality(
            event_raw=event_raw, quote_raw=quote_raw, bar=bar)
        event_key = (sym, bar_n, ts, quote_ts, str(raw_bid), str(raw_ask))
        if event_key in self._seen_open_events:
            out["status"] = "duplicate"
            out["actions"] = []
            return out
        self._seen_open_events.add(event_key)
        if quote_invalid_reason is None:
            quote_invalid_reason = causality_reason
        if quote_invalid_reason is not None:
            self._record_quote_incident(sym, bar_n, quote_ts or str(quote_raw or ""), quote_invalid_reason, bar,
                                        event_ts_utc=ts, quote_ts_utc=quote_ts)
            out["status"] = "rejected"
            out["reason"] = quote_invalid_reason
            return out
        bid = float(raw_bid)
        ask = float(raw_ask)

        def _pending_kwargs() -> dict[str, Any]:
            return {"open_event_key": event_key, "execution_ts_utc": ts, "event_ts_utc": ts, "quote_ts_utc": quote_ts}

        def _side_to_order(side_name: str) -> tuple[str, float]:
            s = str(side_name).lower()
            if s == "long":
                return "buy", ask
            if s == "short":
                return "sell", bid
            raise ValueError(f"invalid side: {side_name}")

        # Scheduled exit takes precedence over flip on same bar (canonical behavior)
        if st.state in ("REVERSAL", "MOMENTUM", "PENDING_FLIP") and st.scheduled_exit_bar is not None and bar_n >= int(st.scheduled_exit_bar):
            side = "sell" if st.position_side == "long" else "buy"
            px = bid if side == "sell" else ask
            parent = st.current_parent_id
            self.pending.append(PendingAction(symbol=sym, action="exit", side=side, parent_id=parent,
                local_order_id=f"P{parent}-X", reason="scheduled_exit", bar=bar_n, **_pending_kwargs(),
                bid=bid, ask=ask, price=px, is_exit=True, local_parent_id=parent))
            # pending flip actions are cleared on confirmed exit execution
            out["actions"].append("exit")
            # allow fresh same-open entry after scheduled exit (canonical entry_after_exit)
            acts = [a for a in st.pending_actions if a.get("action") == "entry_after_exit" and int(a.get("due_bar", -1)) <= bar_n]
            for act in acts:
                side, px = _side_to_order(act.get("side"))
                parent2 = act.get("parent_id")
                pa = PendingAction(symbol=sym, action="entry", side=side, parent_id=parent2,
                    local_order_id=f"P{parent2}-E", reason=act.get("reason","fresh_signal_after_scheduled_exit"), bar=bar_n, **_pending_kwargs(),
                    bid=bid, ask=ask, price=px, is_entry=True, local_parent_id=parent2)
                pa._signal_meta = {k: act.get(k) for k in ("signal_bar","signal_direction","signal_z","er_t","vol_t")}  # type: ignore[attr-defined]
                self.pending.append(pa)
                out["actions"].append("entry")
            # entry_after_exit pending action cleared on confirmed execution
            return out

        # Flip close+open (canonical: PENDING_FLIP + pending action flip due this bar)
        if st.state == "PENDING_FLIP":
            # resume case: flip_close already committed, only momentum open remains
            acts_open = [a for a in st.pending_actions if a.get("action") == "flip_open_pending" and int(a.get("due_bar", -1)) <= bar_n]
            if acts_open:
                act = acts_open[0]
                parent = act.get("parent_id", st.current_parent_id)
                mom_side = act.get("side") or ("short" if st.position_side == "long" else "long")
                side_open, px_open = _side_to_order(mom_side)
                self.pending.append(PendingAction(symbol=sym, action="flip_open", side=side_open, parent_id=parent,
                    local_order_id=f"P{parent}-MO", reason="flip_momentum_open", bar=bar_n, **_pending_kwargs(),
                    bid=bid, ask=ask, price=px_open, is_flip_open=True, local_parent_id=parent))
                out["actions"].append("flip_open")
                return out
            acts = [a for a in st.pending_actions if a.get("action") == "flip" and int(a.get("due_bar", -1)) <= bar_n]
            if acts:
                act = acts[0]
                parent = act.get("parent_id", st.current_parent_id)
                # close reversal
                side_close = "sell" if st.position_side == "long" else "buy"
                px_close = bid if side_close == "sell" else ask
                self.pending.append(PendingAction(symbol=sym, action="flip_close", side=side_close, parent_id=parent,
                    local_order_id=f"P{parent}-FC", reason="flip_close", bar=bar_n, **_pending_kwargs(),
                    bid=bid, ask=ask, price=px_close, is_flip_close=True, local_parent_id=parent))
                # open momentum in opposite direction (canonical action may carry side)
                mom_side = act.get("side") or ("short" if st.position_side == "long" else "long")
                side_open, px_open = _side_to_order(mom_side)
                self.pending.append(PendingAction(symbol=sym, action="flip_open", side=side_open, parent_id=parent,
                    local_order_id=f"P{parent}-MO", reason="flip_momentum_open", bar=bar_n, **_pending_kwargs(),
                    bid=bid, ask=ask, price=px_open, is_flip_open=True, local_parent_id=parent))
                # flip pending action cleared on confirmed execution
                out["actions"].append("flip")
                return out

        # Fresh entry actions (canonical: PENDING_ENTRY)
        if st.state in ("FLAT", "PENDING_ENTRY"):
            acts = [a for a in st.pending_actions if a.get("action") in ("entry","entry_after_exit") and int(a.get("due_bar", -1)) <= bar_n]
            for act in acts:
                side, px = _side_to_order(act.get("side"))
                parent = act.get("parent_id")
                local = f"P{parent}-E"
                pa = PendingAction(symbol=sym, action="entry", side=side, parent_id=parent,
                    local_order_id=local, reason=act.get("reason","entry"), bar=bar_n, **_pending_kwargs(),
                    bid=bid, ask=ask, price=px, is_entry=True, local_parent_id=parent)
                pa._signal_meta = {k: act.get(k) for k in ("signal_bar","signal_direction","signal_z","er_t","vol_t")}  # type: ignore[attr-defined]
                self.pending.append(pa)
                out["actions"].append("entry")
            # pending entry actions cleared on confirmed execution
        return out

    # ---------- execution ----------
    def process_pending(self, *, ts_utc: str, fx_quotes: dict[str, float] | None = None,
                        market_marks: dict[str, dict[str, Any]] | None = None,
                        fx_sources: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Execute all pending actions in deterministic order.

        fx_quotes: symbol -> quote_to_usd_rate for execution (decision). USD symbols can be omitted.
        market_marks: symbol -> {bid,ask,mark_ts,quote_to_usd_rate,...} for valuation of other positions.
        fx_sources: symbol -> fx_source dict.

        Quote availability is checked against the execution event timestamp ts_utc
        before staging/confirming any order; rejected quotes preserve pending actions
        and financial state. Risk-increasing allocations require complete causal
        decision-time valuation of every existing position.
        """
        from .recovery import check_quarantine, SleeveFailure
        check_quarantine(self.account.conn, self.account.account_run_id)
        fx_quotes = fx_quotes or {}
        market_marks = market_marks or {}
        fx_sources = fx_sources or {}
        try:
            ets = self._normalize_ts_utc(ts_utc, "execution_ts_utc")
        except Exception:
            self._record_quote_incident("ALL", -1, "", "missing_execution_timestamp", {"ts_utc": ts_utc})
            return []
        event_iso = ets.isoformat()

        # deterministic order: liquidations/flip_close first, then flip_open, then entries; by symbol
        def key(a: PendingAction):
            rank = 0 if (a.is_exit or a.is_flip_close) else (1 if a.is_flip_open else 2)
            return (rank, a.symbol, a.local_order_id)

        held: list[PendingAction] = []
        actions: list[PendingAction] = []
        for a in sorted(self.pending, key=key):
            reason = None
            qts_iso = a.quote_ts_utc
            if a.event_ts_utc is not None:
                try:
                    if self._normalize_ts_utc(a.event_ts_utc, "event_ts_utc") != ets:
                        reason = "quote_execution_timestamp_mismatch"
                except Exception:
                    reason = "malformed_execution_timestamp"
            if reason is None and (a.quote_ts_utc is not None or a.event_ts_utc is not None):
                reason, _, qts_iso = self._check_quote_causality(
                    event_raw=event_iso, quote_raw=a.quote_ts_utc,
                    bar={"bar": a.bar, "bid": a.bid, "ask": a.ask, "quote_ts_utc": a.quote_ts_utc})
            if reason is not None:
                self._record_quote_incident(a.symbol, a.bar if a.bar is not None else -1,
                                            qts_iso or str(a.quote_ts_utc or ""), reason,
                                            {"bar": a.bar, "bid": a.bid, "ask": a.ask,
                                             "quote_ts_utc": a.quote_ts_utc, "event_ts_utc": a.event_ts_utc},
                                            event_ts_utc=event_iso, quote_ts_utc=qts_iso)
                held.append(a)
            else:
                actions.append(a)
        # Preserve rejected-quote actions so a subsequent valid quote executes exactly once.
        self.pending = held

        # common equity snapshot for fresh entries (before any entry this batch)
        # compute after exits/flip_closes but before entries: do in two phases
        results = []
        exits = [a for a in actions if a.is_exit or a.is_flip_close]
        opens = [a for a in actions if a.is_entry or a.is_flip_open]

        # phase 1: exits/closes (risk-reducing; never blocked by unrelated missing marks)
        failed_flip_close: set[tuple[str, int | None]] = set()
        for a in exits:
            res = self._execute_action(a, ts_utc=event_iso, fx_quotes=fx_quotes, market_marks=market_marks, fx_sources=fx_sources, equity_snapshot=None)
            results.append(res)
            if a.is_flip_close and res.get("status") not in ("ok", "duplicate"):
                failed_flip_close.add((a.symbol, a.parent_id))
                # revert strategy state to pre-flip-close canonical position if we marked pending flip
                inst = self.instruments.get(a.symbol)
                if inst is not None and inst.st.state == "PENDING_FLIP":
                    # cannot safely guess side; leave as-is but block momentum open
                    pass

        # refresh decision-time valuation after exits
        val = self._valuation_state(ts_utc=event_iso, market_marks=market_marks, fx_quotes=fx_quotes, fx_sources=fx_sources)
        equity_snapshot = val["equity_usd"]
        remaining_gross_capacity = val["remaining_gross_capacity_usd"]
        if not val["complete"]:
            self._record_valuation_incident(event_iso, val)
            for a in sorted(opens, key=lambda a: (0 if a.is_flip_open else 1, a.symbol, a.local_order_id)):
                # Release only the rejected delivery. Canonical intent survives restore.
                if a.open_event_key is not None:
                    self._seen_open_events.discard(a.open_event_key)
                results.append({"status": "rejected", "reason": "incomplete_valuation", "symbol": a.symbol,
                                "action": a.action, "detail": val["reason"], "incomplete_symbols": val["incomplete_symbols"]})
                self._record_incident(a, "incomplete_valuation",
                                      expected={"complete_decision_valuation": True},
                                      received={"reason": val["reason"], "incomplete_symbols": val["incomplete_symbols"]})
            self.persist_strategy_states()
            return results

        # phase 2: opens (momentum first, then fresh entries)
        opens_sorted = sorted(opens, key=lambda a: (0 if a.is_flip_open else 1, a.symbol, a.local_order_id))
        if self.historical_sessions:
            # Frozen 2C combines both opening legs in one symbol-ordered phase.
            opens_sorted.sort(key=lambda a: (a.symbol, a.local_order_id))
        for a in opens_sorted:
            if a.is_flip_open and (a.symbol, a.parent_id) in failed_flip_close:
                results.append({"status": "rejected", "reason": "flip_close_failed", "symbol": a.symbol, "action": a.action, "parent_id": a.parent_id})
                self._record_incident(a, "flip_close_failed", expected="confirmed_flip_close", received="failed_flip_close")
                continue
            if a.is_entry:
                # fresh entry allocation
                target_usd = equity_snapshot * (1.0 / 28) if self.historical_sessions else equity_snapshot / 28.0
                # apply gross cap incrementally
                if target_usd > remaining_gross_capacity:
                    target_usd = max(0.0, remaining_gross_capacity)
                if target_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "gross_exposure_cap", "symbol": a.symbol, "action": a.action})
                    self._record_incident(a, "gross_exposure_cap", expected={"target_usd": equity_snapshot/28.0}, received={"remaining_gross_capacity": remaining_gross_capacity})
                    self._consume_canonical_open(a)
                    continue
                a._target_usd = target_usd  # type: ignore[attr-defined]
            elif a.is_flip_open:
                # momentum uses confirmed sleeve value
                sleeve = self.account.sleeves.get((a.symbol, int(a.parent_id)))
                row = self.account.conn.execute(
                    "SELECT state,payload_json FROM parent_trades WHERE account_run_id=? AND symbol=? AND parent_id=?",
                    (self.account.account_run_id, a.symbol, a.parent_id)).fetchone()
                stored = json.loads(row[1]) if row else {}
                if not (sleeve and row and row[0] == sleeve.status == "OPEN"
                        and sleeve.symbol == a.symbol and sleeve.parent_id == a.parent_id
                        and sleeve.initial_allocated_usd > 0
                        and all(getattr(sleeve, k) == stored.get(k)
                                for k in ("initial_allocated_usd", "realized_usd", "fees_usd"))):
                    failure = SleeveFailure(self.account.account_run_id, a)
                    if not self.account.conn.in_transaction:
                        failure.persist(self.account.conn)
                    raise failure
                sleeve_usd = sleeve.initial_allocated_usd + sleeve.realized_usd
                if sleeve_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "nonpositive_sleeve", "symbol": a.symbol, "action": a.action})
                    self._consume_canonical_open(a)
                    continue
                if sleeve_usd > remaining_gross_capacity:
                    sleeve_usd = max(0.0, remaining_gross_capacity)
                if sleeve_usd <= 1e-9:
                    results.append({"status": "rejected", "reason": "gross_exposure_cap", "symbol": a.symbol, "action": a.action})
                    self._consume_canonical_open(a)
                    continue
                a._target_usd = sleeve_usd  # type: ignore[attr-defined]
            res = self._execute_action(a, ts_utc=event_iso, fx_quotes=fx_quotes, market_marks=market_marks, fx_sources=fx_sources, equity_snapshot=equity_snapshot)
            results.append(res)
            if res.get("status") == "ok":
                # reduce remaining capacity by notional
                px = float(a.price)
                qty = float(res.get("qty", 0.0))
                mult = 100.0 if a.symbol.upper() == "XAUUSD" else 1.0
                rate = self._fx_rate(a.symbol, fx_quotes)
                if self.historical_sessions:
                    gross = self._gross_exposure_usd(
                        market_marks=dict(market_marks, _event_ts_utc=event_iso),
                        fx_quotes=fx_quotes, fx_sources=fx_sources)
                    remaining_gross_capacity = max(0.0, equity_snapshot - gross)
                else:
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
        hook = self.account._fault_hook
        if hook:
            hook("before_stage")
            hook("during_" + a.action)
        # stage order
        ensure_instrument(self.account.conn, account_run_id=self.account.account_run_id, symbol=sym, contract_multiplier=mult)
        try:
            stage_order(self.account.conn, account_run_id=self.account.account_run_id, order_id=order_id, symbol=sym,
                        side=a.side, qty=qty, bar=a.bar, parent_id=a.parent_id, action=a.action, status='PENDING')
        except sqlite3.IntegrityError:
            existing = self.account.conn.execute(
                "SELECT symbol,side,qty,bar,parent_id,action FROM orders WHERE account_run_id=? AND order_id=?",
                (self.account.account_run_id, order_id)).fetchone()
            if not existing or tuple(existing) != (sym, a.side, qty, a.bar, a.parent_id, a.action):
                raise

        if hook:
            hook("after_stage")
        fill_id = f"F|{order_id}|{a.bar}"
        event_id = f"E|{order_id}|{fill_id}"
        # build valuation marks including current symbol? not needed
        marks = self._marks_for_valuation(execution_sym=sym, bid=a.bid, ask=a.ask, fx_quotes=fx_quotes, market_marks=market_marks, ts_utc=ts_utc, fx_sources=fx_sources)

        # Atomic financial+strategy persistence: apply strategy in memory speculatively,
        # persist strategy_states in the same DB transaction as the fill, rollback both on failure.
        st_snapshot = {sname: inst.get_state() for sname, inst in self.instruments.items()
                       if not self.historical_sessions or sname == sym}
        self._apply_strategy_state(a, qty=qty, price=float(a.price), rate=rate)
        def _before_commit():
            self.persist_strategy_states(manage_tx=False)
            if hook:
                hook("strategy_written")
        try:
            res = self.account.apply_fill(symbol=sym, parent_id=a.parent_id, local_parent_id=a.local_parent_id,
                                          order_id=order_id, local_order_id=a.local_order_id, fill_id=fill_id,
                                          bar=a.bar, execution_ts_utc=ts_utc, side=a.side, qty=qty, price=float(a.price),
                                          multiplier=mult, quote_to_usd_rate=rate, fx_source=fx_source,
                                          event_identity=event_id, reason=a.reason,
                                          is_entry=a.is_entry, is_exit=a.is_exit, is_flip_close=a.is_flip_close, is_flip_open=a.is_flip_open,
                                          initial_allocated_usd=getattr(a, '_target_usd', None) if a.is_entry else None,
                                          bid=a.bid, ask=a.ask, valuation_marks=marks, valuation_date=(ts_utc[:10] if ts_utc else None),
                                          manage_tx=not (self.historical_sessions and self.account.conn.in_transaction),
                                          before_commit=_before_commit)
        except Exception:
            # restore in-memory strategy to match rolled-back DB
            for sname, inst in self.instruments.items():
                if sname in st_snapshot:
                    inst.restore_state(st_snapshot[sname])
            raise

        if res.get("status") == "ok":
            rec = {"status": "ok", "symbol": sym, "action": a.action, "order_id": order_id, "fill_id": fill_id,
                   "qty": qty, "price": float(a.price), "side": a.side, "quote_to_usd_rate": rate,
                   "realized_usd_pnl": res.get("realized_usd_pnl"), "cash_after_usd": res.get("cash_after_usd"),
                   "equity_after_usd": res.get("equity_after_usd"), "parent_id": a.parent_id, "ts_utc": ts_utc}
            self.fill_log.append(rec)
            return rec

        # duplicate: fill was already committed previously; restore canonical DB state.
        if res.get("status") == "duplicate":
            self.restore()
            return {"status": "duplicate", "symbol": sym, "action": a.action, "order_id": order_id, "detail": res}
        # rejected: DB rolled back by apply_fill (manage_tx default). restore strategy memory.
        for sname, inst in self.instruments.items():
            if sname in st_snapshot:
                inst.restore_state(st_snapshot[sname])
        # if apply_fill returned rejected with incident and manage_tx True, incident was already persisted.
        return {"status": res.get("status"), "symbol": sym, "action": a.action, "order_id": order_id, "detail": res}

    def _consume_canonical_open(self, a: PendingAction) -> None:
        """Consume a terminal-rejected canonical open so it cannot retry with a later price."""
        inst = self.instruments.get(a.symbol)
        if inst is None:
            return
        st = inst.st
        if a.is_entry:
            st.pending_actions = [x for x in st.pending_actions
                                  if not (x.get('action') in ('entry', 'entry_after_exit')
                                          and int(x.get('parent_id', -10**9)) == int(a.parent_id or -10**9)
                                          and int(x.get('due_bar', -1)) <= int(a.bar if a.bar is not None else -1))]
            # terminal cap rejection: release PENDING_ENTRY so later signals are not blocked forever
            if st.state == "PENDING_ENTRY" and not any(x.get('action') in ('entry', 'entry_after_exit') for x in st.pending_actions):
                st.state = "FLAT"
        elif a.is_flip_open:
            st.pending_actions = [x for x in st.pending_actions
                                  if not (x.get('action') in ('flip', 'flip_open_pending')
                                          and int(x.get('parent_id', -10**9)) == int(a.parent_id or -10**9))]
            # flip_close already liquidated the reversal; a cap-blocked momentum leg leaves no position
            if st.state == "PENDING_FLIP" and not any(x.get('action') in ('flip', 'flip_open_pending') for x in st.pending_actions):
                st.state = "FLAT"
                st.scheduled_exit_bar = None
                st.remaining_holding_bars = None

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
            # transfer canonical signal metadata (fix stale shared-open metadata)
            meta = getattr(a, '_signal_meta', None) or {}
            if meta.get('signal_bar') is not None:
                st.original_signal_bar = meta.get('signal_bar')
            st.original_signal_timestamp = a.execution_ts_utc
            if meta.get('signal_direction') is not None:
                st.original_signal_direction = meta.get('signal_direction')
            if meta.get('signal_z') is not None:
                st.signal_z = meta.get('signal_z')
            if meta.get('er_t') is not None:
                st.regime_er = meta.get('er_t')
            if meta.get('vol_t') is not None:
                st.regime_vol = meta.get('vol_t')
            st.flip_decision_bar = None
            st.flip_execution_bar = None
            st.flip_direction = None
            # If scheduled_exit_bar missing (should not happen for canonical flow), set canonical formula
            if st.scheduled_exit_bar is None and a.bar is not None:
                # entry at bar i means signal was at i-1 => scheduled exit i + HOLD_BARS? canonical sets i+1+HOLD_BARS at signal bar
                # safest: entry_bar + HOLD_BARS
                st.scheduled_exit_bar = int(a.bar) + HOLD_BARS
            if st.scheduled_exit_bar is not None and a.bar is not None:
                st.remaining_holding_bars = max(0, int(st.scheduled_exit_bar) - int(a.bar))
            # consume the pending entry action now that fill is confirmed
            st.pending_actions = [x for x in st.pending_actions if not (x.get('action') in ('entry','entry_after_exit') and int(x.get('parent_id', -10**9)) == int(a.parent_id) and int(x.get('due_bar', -1)) <= int(a.bar))]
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
            st.flip_direction = None
            # original_signal_* / regime are overwritten by next entry; do not wipe here
            # because entry_after_exit may be in same batch and metadata was already transferred.
            # consume any flip pending actions for this parent
            st.pending_actions = [x for x in st.pending_actions if not (int(x.get('parent_id', -10**9)) == int(a.parent_id) and x.get('action') in ('flip','flip_close','flip_open'))]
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
            # transform flip pending action into flip_open_pending so momentum can resume after interruption
            new_actions = []
            for x in st.pending_actions:
                if int(x.get('parent_id', -10**9)) == int(a.parent_id) and x.get('action') == 'flip':
                    mom_side = x.get('side') or ('long' if a.side == 'buy' else 'short')
                    new_actions.append({**x, 'action': 'flip_open_pending', 'side': mom_side, 'due_bar': int(a.bar)})
                else:
                    new_actions.append(x)
            st.pending_actions = new_actions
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
            # consume flip_open_pending marker
            st.pending_actions = [x for x in st.pending_actions if not (int(x.get('parent_id', -10**9)) == int(a.parent_id) and x.get('action') in ('flip_open_pending','flip'))]

    # ---------- valuation / helpers ----------
    def _fx_rate(self, symbol: str, fx_quotes: dict[str, float]) -> float:
        if symbol.upper().endswith('USD'):
            return 1.0
        if symbol in fx_quotes:
            return float(fx_quotes[symbol])
        raise ValueError(f"missing fx quote for {symbol}")

    def _validate_position_mark(self, *, sym: str, pos, m: dict[str, Any], event_dt,
                                fx_quotes: dict[str, float], fx_sources: dict[str, Any]) -> tuple[float | None, float | None, str | None, dict[str, Any] | None]:
        """Independently validate a decision-time mark + conversion FX for an existing position.

        Returns (rate, liquidation_mark_price, reason, fx_source). Never fabricates
        missing bid/ask, entry prices, or FX=1.0 for non-USD instruments.
        """
        import math as _math
        from .valuation import validate_fx_observation
        bid_raw, ask_raw = m.get('bid'), m.get('ask')
        if bid_raw is None or ask_raw is None:
            return None, None, "missing_mark_bid_ask", None
        try:
            bid, ask = float(bid_raw), float(ask_raw)
        except Exception:
            return None, None, "invalid_mark_bid_ask", None
        if not (_math.isfinite(bid) and _math.isfinite(ask)) or bid <= 0 or ask <= 0 or ask < bid:
            return None, None, "invalid_mark_bid_ask", None
        aliases = [m[k] for k in ("mark_ts", "instrument_obs_ts", "observation_ts") if k in m]
        if not aliases or any(v is None or not str(v).strip() for v in aliases):
            return None, None, "missing_mark_timestamp", None
        try:
            times = {self._normalize_ts_utc(v, "mark_ts") for v in aliases}
        except (ValueError, OverflowError):
            return None, None, "malformed_mark_timestamp", None
        if len(times) != 1:
            return None, None, "conflicting_mark_timestamp", None
        mdt = times.pop()
        if mdt > event_dt:
            return None, None, "future_mark_timestamp", None
        max_stale = self.max_mark_staleness_sec
        if max_stale is not None and (event_dt - mdt).total_seconds() > float(max_stale):
            return None, None, "stale_mark_timestamp", None
        is_usd = sym.upper().endswith('USD')
        if is_usd:
            rate = m.get('quote_to_usd_rate', 1.0)
            try:
                rate = float(rate)
            except Exception:
                return None, None, "invalid_conversion_fx", None
            if not _math.isfinite(rate) or rate <= 0 or abs(rate - 1.0) > 1e-9:
                return None, None, "invalid_conversion_fx", None
            fx_src = {"source_symbol": "USD", "source_price": 1.0, "direction": "identity",
                      "source_date": event_dt.date().isoformat(), "source_ts": event_dt.isoformat()}
        else:
            rate = m.get('quote_to_usd_rate')
            if rate is None:
                rate = fx_quotes.get(sym)
            src = m.get('fx_source') or {k: m.get(k) for k in
                                         ('source_symbol', 'source_ts', 'fx_source_ts', 'observation_ts',
                                          'source_date', 'source_price', 'direction')
                                         if m.get(k) is not None}
            if not src and sym in fx_sources:
                src = fx_sources[sym]
            if rate is None or not src:
                return None, None, "missing_conversion_fx", None
            try:
                info = validate_fx_observation(symbol=sym, fx_source=src, quote_to_usd_rate=float(rate),
                                               execution_ts_utc=event_dt.isoformat(),
                                               environment=self.account.environment, mode='decision',
                                               purpose='valuation')
            except Exception:
                return None, None, "invalid_or_future_fx_observation", None
            if info.get("obs_dt"):
                try:
                    obs_dt = self._normalize_ts_utc(info["obs_dt"], "fx_observation_ts")
                    max_stale = getattr(self, "max_mark_staleness_sec", None)
                    if max_stale is not None and (event_dt - obs_dt).total_seconds() > float(max_stale):
                        return None, None, "stale_fx_observation", None
                except Exception:
                    return None, None, "invalid_or_future_fx_observation", None
            rate, fx_src = float(rate), dict(src)
        mark = liquidation_mark(signed_qty=pos.quantity, bid=bid, ask=ask)
        return rate, mark, None, fx_src

    def _valuation_state(self, *, ts_utc: str, market_marks: dict[str, dict[str, Any]],
                         fx_quotes: dict[str, float], fx_sources: dict[str, Any] | None = None) -> dict[str, Any]:
        """Decision-time equity/gross from reliable marks only; hard gate on incompleteness."""
        try:
            ets = self._normalize_ts_utc(ts_utc, "execution_ts_utc")
        except Exception:
            return {"complete": False, "reason": "missing_execution_timestamp", "incomplete_symbols": [],
                    "equity_usd": float(self.account.cash_usd), "gross_exposure_usd": 0.0,
                    "remaining_gross_capacity_usd": 0.0, "unrealized_usd": 0.0}
        fx_sources = fx_sources or {}
        unreal, gross = 0.0, 0.0
        incomplete: list[dict[str, Any]] = []
        first_reason = None
        for sym, pos in self.account.positions.items():
            if abs(pos.quantity) == 0:
                continue
            rate, mark, reason, _ = self._validate_position_mark(
                sym=sym, pos=pos, m=market_marks.get(sym) or {}, event_dt=ets,
                fx_quotes=fx_quotes, fx_sources=fx_sources)
            if reason is not None:
                incomplete.append({"symbol": sym, "reason": reason})
                if first_reason is None:
                    first_reason = reason
                continue  # never fabricate a valuation input
            unreal += mark_position_usd(signed_qty=pos.quantity, avg_entry_price=pos.avg_entry_price,
                                        mark_price=mark, multiplier=pos.multiplier, quote_to_usd_rate=rate)
            gross += abs(pos.quantity) * mark * float(pos.multiplier) * rate
        equity = float(self.account.cash_usd + unreal)
        complete = len(incomplete) == 0
        return {
            "complete": complete,
            "reason": first_reason,
            "incomplete_symbols": incomplete,
            "equity_usd": equity,
            "gross_exposure_usd": gross,
            "remaining_gross_capacity_usd": max(0.0, 1.0 * equity - gross) if complete else 0.0,
            "unrealized_usd": unreal,
        }

    def _equity_snapshot(self, *, ts_utc: str, market_marks: dict[str, dict[str, Any]],
                         fx_quotes: dict[str, float], fx_sources: dict[str, Any] | None = None) -> float:
        val = self._valuation_state(ts_utc=ts_utc, market_marks=market_marks, fx_quotes=fx_quotes, fx_sources=fx_sources)
        if not val["complete"]:
            raise ValueError(f"incomplete decision-time valuation: {val['incomplete_symbols']}")
        return val["equity_usd"]

    def _gross_exposure_usd(self, *, market_marks: dict[str, dict[str, Any]],
                            fx_quotes: dict[str, float], fx_sources: dict[str, Any] | None = None) -> float:
        try:
            ets = self._normalize_ts_utc(market_marks.get("_event_ts_utc") or "2000-01-01T00:00:00Z", "execution_ts_utc")
        except Exception:
            ets = self._normalize_ts_utc("2000-01-01T00:00:00Z", "execution_ts_utc")
        val = self._valuation_state(ts_utc=ets.isoformat(), market_marks=market_marks,
                                    fx_quotes=fx_quotes, fx_sources=fx_sources)
        if not val["complete"]:
            raise ValueError(f"incomplete decision-time valuation: {val['incomplete_symbols']}")
        return val["gross_exposure_usd"]

    def _record_valuation_incident(self, event_iso: str, val: dict[str, Any]) -> None:
        from .database import record_incident
        record_incident(self.account.conn, account_run_id=self.account.account_run_id,
                        event_identity=f"coord_val|{event_iso}|{val['reason']}",
                        symbol=None, order_id=None, fill_id=None,
                        category="incomplete_decision_valuation",
                        expected={"complete_decision_valuation": True, "max_gross_leverage": 1.0},
                        received={"reason": val["reason"], "incomplete_symbols": val["incomplete_symbols"]},
                        resolution_status="blocked_new_allocation", dedupe=True)

    def _marks_for_valuation(self, *, execution_sym: str, bid: float | None, ask: float | None,
                             fx_quotes: dict[str, float], market_marks: dict[str, dict[str, Any]],
                             ts_utc: str, fx_sources: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
        marks: dict[str, dict[str, Any]] = {}
        try:
            ets = self._normalize_ts_utc(ts_utc, "execution_ts_utc")
        except Exception:
            return marks
        for sym, pos in self.account.positions.items():
            if abs(pos.quantity) == 0 or sym == execution_sym:
                continue
            m = dict(market_marks.get(sym) or {})
            rate, _, reason, fx_src = self._validate_position_mark(
                sym=sym, pos=pos, m=m, event_dt=ets, fx_quotes=fx_quotes, fx_sources=fx_sources or {})
            if reason is not None:
                # Cannot value reliably: do not pass fabricated marks to accounting.
                continue
            mark = dict(m)
            mark["quote_to_usd_rate"] = rate
            if fx_src is not None:
                mark["fx_source"] = fx_src
            marks[sym] = mark
        return marks

    def session_inputs(self, *, opens, market_marks, fx_sources):
        """Capture raw inputs before execution, including intents later denied by the cap."""
        return json.loads(json.dumps({
            "opens": opens, "decision_marks": market_marks, "fx_sources": fx_sources,
            "intents": [{k: getattr(a, k) for k in
                         ("symbol", "parent_id", "action", "side", "reason", "bar")}
                        for a in self.pending],
        }, allow_nan=False))

    def record_daily_valuation(self, *, date: str, marks: dict[str, dict[str, Any]],
                               ts_utc: str | None = None, audit_inputs=None) -> dict[str, Any]:
        return self.account.record_daily_valuation(date=date, marks=marks, ts_utc=ts_utc,
                                                   audit_inputs=audit_inputs)

    def persist_strategy_states(self, *, manage_tx: bool = True) -> None:
        from .database import transaction, utc_now
        def _write():
            for sym, inst in self.instruments.items():
                self.account.conn.execute(
                    """INSERT OR REPLACE INTO strategy_states(account_run_id,symbol,bar_index,state_json,updated_at_utc)
                       VALUES (?,?,?,?,?)""",
                    (self.account.account_run_id, sym, int(inst.st.last_processed_completed_bar),
                     json.dumps(inst.get_state(), sort_keys=True), utc_now()),
                )
        if manage_tx:
            with transaction(self.account.conn):
                _write()
        else:
            _write()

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

    def _record_quote_incident(self, symbol: str, bar_n: int, ts: str, reason: str, bar: dict[str, Any],
                               *, event_ts_utc: str | None = None, quote_ts_utc: str | None = None) -> None:
        from .database import record_incident
        record_incident(self.account.conn, account_run_id=self.account.account_run_id,
                        event_identity=f"coord_quote|{symbol}|{bar_n}|{reason}|{quote_ts_utc or ts}|{event_ts_utc or ''}",
                        symbol=symbol, order_id=None, fill_id=None,
                        category=reason,
                        expected={"bid": "finite>0", "ask": "finite>0", "ask_ge_bid": True,
                                  "quote_ts_le_event_ts": True},
                        received={"bar": bar_n, "ts_utc": ts, "event_ts_utc": event_ts_utc,
                                  "quote_ts_utc": quote_ts_utc, "bid": bar.get("bid"), "ask": bar.get("ask"),
                                  "open": bar.get("open")},
                        resolution_status="rejected", dedupe=True)

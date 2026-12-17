"""Production event-driven Strategy C engine.

Reuses verified frozen logic from scripts/strategy_execution.py and scripts/mr_alpha.py.
Decisions are causal: only completed bars up to current event are used.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Callable

import numpy as np
import pandas as pd

from .state import InstrumentState, PendingAction, PositionState, Transition
from .indicators import ZWIN, ER_WIN, VOL_WIN, PCTL_WINDOW, PCTL_MIN, HOLD_BARS, zscore_at, efficiency_ratio_at, vol_at, causal_percentile_at, tercile, cross_sign

# Reuse verified execution engine
from qtrading.execution.engine import ExecutionEngine, Order

# Also expose verified reference functions for parity checks (not used for decisions here except by importers)
try:
    from scripts.strategy_execution import crossings as verified_crossings, run_c_series as verified_run_c_series
    from scripts.mr_alpha import causal_percentile as verified_causal_percentile
    from regime_alpha import tercile as verified_tercile
except Exception:  # package import context
    verified_crossings = None
    verified_run_c_series = None
    verified_causal_percentile = None
    verified_tercile = None


def _event_id(symbol: str, kind: str, bar: int, seq: int = 0) -> str:
    return f"{symbol}|{kind}|{bar}|{seq}"


class StrategyCInstrument:
    """One-instrument Strategy C state machine.

    This wraps the verified frozen C rules. It uses the same indicator/threshold
    definitions as the historical implementation.
    """

    def __init__(self, symbol: str, initial_capital: float = 1.0, max_leverage: float = 1e9):
        self.symbol = symbol
        self.st = InstrumentState(symbol=symbol)
        self.initial_capital = initial_capital
        self.max_leverage = max_leverage
        self.engine = ExecutionEngine(initial_capital=initial_capital, max_leverage=max_leverage)
        # history buffers (completed bars only)
        self.close: list[float] = []
        self.open: list[float] = []
        self.spread: list[float] = []
        self.dates: list[Any] = []
        self.er: list[float] = []
        self.vol: list[float] = []
        # outputs
        self.fills: list[dict[str, Any]] = []
        self.parents: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []
        self.terminal_rows: list[dict[str, Any]] = []
        # causality guard
        self._max_seen_bar = -1

    # ----------------- persistence -----------------
    def get_state(self) -> dict[str, Any]:
        return {
            "state": self.st.to_dict(),
            "engine": {
                "cash": self.engine.cash,
                "realized": self.engine.realized,
                "fees": self.engine.fees,
                "pos_qty": self.engine.pos.quantity,
                "pos_avg": self.engine.pos.avg_entry,
                "pos_symbol": self.engine.pos.symbol,
                "pos_id": self.engine.pos.position_id,
                "status": self.engine.status.value,
                "failed_at": self.engine.failed_at,
                "terminal_equity": self.engine.terminal_equity,
                "seen_orders": sorted(self.engine.seen_orders),
                "fills_n": len(self.engine.fills),
            },
            "buffers": {
                "close": self.close, "open": self.open, "spread": self.spread,
                "dates": [str(x) for x in self.dates], "er": self.er, "vol": self.vol,
            },
            "outputs": {"fills": self.fills, "parents": self.parents, "signals": self.signals, "terminal_rows": self.terminal_rows},
            "max_seen_bar": self._max_seen_bar,
        }

    def restore_state(self, payload: dict[str, Any]) -> None:
        self.st = InstrumentState.from_dict(payload["state"])
        b = payload["buffers"]
        self.close, self.open, self.spread = list(b["close"]), list(b["open"]), list(b["spread"])
        self.dates = list(b["dates"])
        self.er = list(b["er"])
        self.vol = list(b["vol"])
        o = payload["outputs"]
        self.fills, self.parents, self.signals, self.terminal_rows = list(o["fills"]), list(o["parents"]), list(o["signals"]), list(o["terminal_rows"])
        self._max_seen_bar = payload.get("max_seen_bar", self.st.last_processed_completed_bar)
        # restore engine minimally (for replay we reconstruct engine state by replaying from scratch or by stored snapshot)
        e = payload["engine"]
        self.engine = ExecutionEngine(initial_capital=self.initial_capital, max_leverage=self.max_leverage)
        self.engine.cash = e["cash"]
        self.engine.realized = e["realized"]
        self.engine.fees = e["fees"]
        self.engine.pos.quantity = e["pos_qty"]
        self.engine.pos.avg_entry = e["pos_avg"]
        self.engine.pos.symbol = e["pos_symbol"]
        self.engine.pos.position_id = e["pos_id"]
        self.engine.seen_orders = set(e.get("seen_orders", []))
        # status/terminal
        from qtrading.execution.engine import AccountStatus
        self.engine.status = AccountStatus(e["status"])
        self.engine.failed_at = e.get("failed_at")
        self.engine.terminal_equity = e.get("terminal_equity")

    # ----------------- helpers -----------------
    def _stamp(self, i: int):
        if i < 0 or i >= len(self.dates):
            return None
        v = self.dates[i]
        # normalize to YYYY-MM-DD string for parity/portfolio compatibility
        try:
            import pandas as _pd
            return str(_pd.Timestamp(v).date())
        except Exception:
            return str(v)

    def _log_transition(self, event_id: str, bar: int, from_state: str, to_state: str, reason: str, **details):
        tr = Transition(event_id=event_id, bar=bar, date=str(self._stamp(bar)) if bar >= 0 and bar < len(self.dates) else None,
                        from_state=from_state, to_state=to_state, reason=reason, details=details)
        self.st.transition_history.append(tr.to_dict())
        self.st.state = to_state

    def _mark_event(self, event_id: str, bar: int):
        if event_id in self.st.processed_event_ids:
            return False
        self.st.processed_event_ids.append(event_id)
        # keep bounded in-memory list; full audit belongs in DB in 3C
        if len(self.st.processed_event_ids) > 5000:
            self.st.processed_event_ids = self.st.processed_event_ids[-2000:]
        self.st.last_processed_event_id = event_id
        self.st.last_processed_completed_bar = max(self.st.last_processed_completed_bar, bar)
        return True

    def _log_signal(self, bar: int, sign: int, disposition: str, parent_id=None, z=None, er_t=None, vol_t=None):
        self.signals.append({
            "symbol": self.symbol, "signal_bar": bar,
            "signal_date": self._stamp(bar), "sign": sign, "z": z,
            "er_t": er_t, "vol_t": vol_t,
            "regime_ok": bool(er_t == 2 and vol_t == 2),
            "disposition": disposition, "parent": parent_id,
        })

    def _append_fill(self, f, parent: int, signal_bar: int, leg: str, reason: str, bar: int,
                     flip_decision_bar=None, post_close_equity=None, momentum_sizing_price=None, original_sched=None):
        row = {
            "symbol": self.symbol, "parent": parent, "signal_bar": signal_bar,
            "leg": leg, "fill_id": f.fill_id, "order_id": f.order_id,
            "bar": bar, "date": self._stamp(bar),
            "side": f.side, "qty": f.signed_qty_delta, "bid": f.bid, "ask": f.ask,
            "price": f.price, "fees": f.commission, "multiplier": 1.0,
            "cash_after": f.cash_after, "equity_after": f.equity_after,
            "reason": reason, "flip_decision_bar": flip_decision_bar,
            "post_close_equity": post_close_equity,
            "momentum_sizing_price": momentum_sizing_price,
            "original_scheduled_exit_bar": original_sched,
        }
        self.fills.append(row)
        self.st.last_fill_bar = bar
        self.st.last_fill_price = float(f.price)
        return row

    # ----------------- indicator snapshot (causal) -----------------
    def _indicator_snapshot(self, i: int) -> dict[str, Any]:
        # i is completed bar index
        z = zscore_at(np.asarray(self.close), i)
        z_prev = zscore_at(np.asarray(self.close), i - 1) if i > 0 else np.nan
        er = efficiency_ratio_at(np.asarray(self.close), i)
        v = vol_at(np.asarray(self.close), i)
        er_hist = np.asarray([efficiency_ratio_at(np.asarray(self.close), j) for j in range(0, i + 1)])  # small n incremental; optimize below in batch helper
        # but this is too slow for full history; we use incremental caches computed in on_bar_close
        return {"z": z, "z_prev": z_prev, "er": er, "vol": v}

    def _compute_regime_terciles(self, i: int) -> tuple[float, float, float, float]:
        # Uses causal percentile over past window incl current.
        close = np.asarray(self.close, dtype=float)
        er = efficiency_ratio_at(close, i)
        vol = vol_at(close, i)
        # For causal percentile we need series up to i; compute using cached arrays
        er_series = np.asarray(self.er[:i+1], dtype=float)
        vol_series = np.asarray(self.vol[:i+1], dtype=float)
        er_pct = causal_percentile_at(er_series, i)
        vol_pct = causal_percentile_at(vol_series, i)
        return er, vol, tercile(er_pct), tercile(vol_pct)

    # ----------------- core decisions -----------------
    def on_bar_close(self, bar: dict[str, Any]) -> dict[str, Any]:
        """Process completed bar. bar has: bar_index, date, open, close, spread, high, low."""
        i = int(bar["bar_index"])
        event_id = _event_id(self.symbol, "bar_close", i)
        if i <= self.st.last_processed_completed_bar and event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        # duplicate/out-of-order protection
        if event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        if i != len(self.close):
            # allow exact next bar only
            if i < len(self.close):
                return {"status": "duplicate_or_old", "event_id": event_id}
            raise ValueError(f"out-of-order bar: got {i} expected {len(self.close)} for {self.symbol}")

        self.close.append(float(bar["close"]))
        self.open.append(float(bar["open"]))
        self.spread.append(float(bar["spread"]))
        self.dates.append(bar.get("date"))
        self.er.append(efficiency_ratio_at(np.asarray(self.close), i))
        self.vol.append(vol_at(np.asarray(self.close), i))
        self._max_seen_bar = i

        # compute indicators causally
        z = zscore_at(np.asarray(self.close), i)
        z_prev = zscore_at(np.asarray(self.close), i - 1) if i > 0 else np.nan
        er_t, vol_t = self._regime_at(i)
        sig = cross_sign(z_prev, z)

        actions: list[dict[str, Any]] = []
        st = self.st

        # Scheduled liquidation is handled at session open of sched bar; here we only record signals.
        # But we must detect signals on completed bars.
        if sig is not None:
            if st.state == PositionState.REVERSAL.value:
                if sig == st.original_signal_direction and er_t == 2 and vol_t == 2 and (i + 1) < (st.scheduled_exit_bar or -10**9):
                    # qualifying repeat -> flip at next open
                    self._log_signal(i, sig, "flip", st.current_parent_id, z, er_t, vol_t)
                    st.flip_decision_bar = i
                    st.pending_actions.append(PendingAction(action="flip", reason="qualifying_repeat", due_bar=i+1,
                                                            side=None, parent_id=st.current_parent_id, signal_bar=i,
                                                            order_id=f"P{st.current_parent_id}-X").to_dict())
                    self._log_transition(event_id, i, st.state, PositionState.PENDING_FLIP.value, "qualifying_repeat", signal_bar=i)
                    actions.append({"action": "schedule_flip", "due_bar": i+1})
                elif sig == st.original_signal_direction and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_expiring", st.current_parent_id, z, er_t, vol_t)
                elif sig == st.original_signal_direction:
                    self._log_signal(i, sig, "blocked_regime", st.current_parent_id, z, er_t, vol_t)
                else:
                    self._log_signal(i, sig, "blocked_opposite", st.current_parent_id, z, er_t, vol_t)
            elif st.state == PositionState.MOMENTUM.value:
                if (i + 1) == (st.scheduled_exit_bar or -10**9) and er_t == 2 and vol_t == 2:
                    # b+20 boundary during momentum: cannot flip; but crossing may become fresh entry after scheduled liquidation at same open.
                    self._log_signal(i, sig, "blocked_momentum_expiring", st.current_parent_id, z, er_t, vol_t)
                    st.parent_trade_id += 1
                    pid = st.parent_trade_id
                    st.pending_actions.append(PendingAction(action="entry_after_exit", reason="fresh_signal_after_scheduled_exit", due_bar=i+1,
                                                            side=("long" if -sig > 0 else "short"), parent_id=pid, signal_bar=i,
                                                            order_id=f"P{pid}-E").to_dict())
                    st.pending_actions[-1]["signal_z"] = float(z) if np.isfinite(z) else None
                    st.pending_actions[-1]["signal_direction"] = int(sig)
                    st.pending_actions[-1]["er_t"] = er_t
                    st.pending_actions[-1]["vol_t"] = vol_t
                    st.pending_actions[-1]["er"] = self.er[i]
                    st.pending_actions[-1]["vol"] = self.vol[i]
                    actions.append({"action": "schedule_entry_after_exit", "due_bar": i+1, "parent": pid})
                elif sig == st.original_signal_direction and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_momentum_repeat", st.current_parent_id, z, er_t, vol_t)
                elif sig == st.original_signal_direction:
                    self._log_signal(i, sig, "blocked_momentum_regime", st.current_parent_id, z, er_t, vol_t)
                else:
                    self._log_signal(i, sig, "blocked_momentum_opposite", st.current_parent_id, z, er_t, vol_t)
            elif st.state == PositionState.FLAT.value:
                if er_t == 2 and vol_t == 2:
                    # fresh entry at next open
                    st.parent_trade_id += 1
                    pid = st.parent_trade_id
                    st.current_parent_id = pid
                    st.original_signal_bar = i
                    st.original_signal_timestamp = str(self._stamp(i))
                    st.original_signal_direction = int(sig)
                    st.signal_z = float(z) if np.isfinite(z) else None
                    st.regime_classification = {"er_t": er_t, "vol_t": vol_t, "er": self.er[i], "vol": self.vol[i]}
                    st.entry_bar = i + 1
                    st.scheduled_exit_bar = i + 1 + HOLD_BARS
                    st.flip_decision_bar = None
                    st.flip_execution_bar = None
                    st.post_close_sleeve_equity = None
                    st.momentum_sizing_price = None
                    st.pending_actions.append(PendingAction(action="entry", reason="fresh_signal", due_bar=i+1,
                                                            side=("long" if -sig > 0 else "short"),
                                                            parent_id=pid, signal_bar=i,
                                                            order_id=f"P{pid}-E").to_dict())
                    self._log_signal(i, sig, "entered", pid, z, er_t, vol_t)
                    self._log_transition(event_id, i, st.state, PositionState.PENDING_ENTRY.value, "fresh_signal", signal_bar=i, due_bar=i+1)
                    actions.append({"action": "schedule_entry", "due_bar": i+1, "parent": pid})
                else:
                    self._log_signal(i, sig, "skipped_regime", None, z, er_t, vol_t)
            elif st.state in (PositionState.PENDING_ENTRY.value, PositionState.PENDING_FLIP.value, PositionState.PENDING_EXIT.value):
                # shouldn't normally occur on close; record as blocked
                self._log_signal(i, sig, "blocked_pending", st.current_parent_id, z, er_t, vol_t)

        self._mark_event(event_id, i)
        return {"status": "ok", "event_id": event_id, "bar": i, "z": z, "er_t": er_t, "vol_t": vol_t, "signal": sig, "actions": actions}


    def _regime_at(self, i: int) -> tuple[int, int]:
        er_series = np.asarray(self.er[: i + 1], dtype=float)
        vol_series = np.asarray(self.vol[: i + 1], dtype=float)
        er_pct = causal_percentile_at(er_series, i)
        vol_pct = causal_percentile_at(vol_series, i)
        er_t = tercile(er_pct)
        vol_t = tercile(vol_pct)
        if not np.isfinite(er_t) or not np.isfinite(vol_t):
            return (-1, -1)
        return int(er_t), int(vol_t)

    def on_session_open(self, bar: dict[str, Any]) -> dict[str, Any]:
        """Process session open for bar_index (execution time for decisions made on bar_index-1)."""
        i = int(bar["bar_index"])
        event_id = _event_id(self.symbol, "session_open", i)
        if event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        if i >= len(self.close) or i >= len(self.open):
            raise ValueError(f"session_open before bar_close for {self.symbol} bar {i}")
        o = float(self.open[i])
        sp = float(self.spread[i])
        bid, ask = o, o + sp
        st = self.st
        results = []

        # 1. scheduled liquidation first
        if st.state in (PositionState.REVERSAL.value, PositionState.MOMENTUM.value, PositionState.PENDING_FLIP.value) and st.scheduled_exit_bar == i:
            st.pending_actions = [a for a in st.pending_actions if not (a.get("due_bar") == i and a.get("action") == "flip")]
            res = self._execute_exit(i, bid, ask, reason="scheduled")
            results.append(res)
            st = self.st

        # 2. pending flip (only if not exited)
        if st.state == PositionState.PENDING_FLIP.value:
            acts = [a for a in st.pending_actions if a.get("action") == "flip" and a.get("due_bar") == i]
            if acts:
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "flip" and a.get("due_bar") == i)]
                res = self._execute_flip(i, bid, ask, acts[0])
                results.append(res)
                st = self.st

        # 3. pending entry
        if st.state == PositionState.PENDING_ENTRY.value:
            acts = [a for a in st.pending_actions if a.get("action") == "entry" and a.get("due_bar") == i]
            if acts:
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "entry" and a.get("due_bar") == i)]
                res = self._execute_entry(i, bid, ask, acts[0])
                results.append(res)

        # 4. post-exit fresh entry (boundary b+20: scheduled exit happened at this same open)
        if st.state == PositionState.FLAT.value:
            acts = [a for a in st.pending_actions if a.get("action") == "entry_after_exit" and a.get("due_bar") == i]
            if acts:
                act = acts[0]
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "entry_after_exit" and a.get("due_bar") == i)]
                # materialize as a normal pending entry then execute
                pid = act.get("parent_id")
                st.current_parent_id = pid
                st.original_signal_bar = act.get("signal_bar")
                st.original_signal_timestamp = str(self._stamp(act.get("signal_bar")))
                st.original_signal_direction = act.get("signal_direction")
                st.signal_z = act.get("signal_z")
                st.regime_classification = {"er_t": act.get("er_t"), "vol_t": act.get("vol_t"), "er": act.get("er"), "vol": act.get("vol")}
                st.entry_bar = i
                st.scheduled_exit_bar = i + HOLD_BARS
                st.flip_decision_bar = None
                st.flip_execution_bar = None
                st.post_close_sleeve_equity = None
                st.momentum_sizing_price = None
                # transition FLAT -> PENDING_ENTRY -> filled
                self._log_transition(_event_id(self.symbol, "post_exit_entry", i), i, PositionState.FLAT.value, PositionState.PENDING_ENTRY.value,
                                     "fresh_signal_after_scheduled_exit", signal_bar=act.get("signal_bar"), due_bar=i)
                # log signal as entered
                self._log_signal(act.get("signal_bar"), act.get("signal_direction"), "entered", pid, act.get("signal_z"), act.get("er_t"), act.get("vol_t"))
                entry_action = {"action":"entry","reason":"fresh_signal","due_bar":i,"side":act.get("side"),"parent_id":pid,"signal_bar":act.get("signal_bar"),"order_id":act.get("order_id")}
                res = self._execute_entry(i, bid, ask, entry_action)
                results.append(res)

        self._mark_event(event_id, i)
        return {"status": "ok", "event_id": event_id, "bar": i, "bid": bid, "ask": ask, "results": results}

    def on_quote(self, quote: dict[str, Any]) -> dict[str, Any]:
        if quote.get("kind") == "session_open":
            return self.on_session_open(quote)
        return {"status": "ignored", "reason": "unsupported_quote_kind"}

    def on_fill(self, fill: dict[str, Any]) -> dict[str, Any]:
        event_id = fill.get("event_id") or _event_id(self.symbol, "fill", int(fill.get("bar", -1)), len(self.fills))
        if not self._mark_event(event_id, int(fill.get("bar", -1))):
            return {"status": "duplicate", "event_id": event_id}
        return {"status": "ok", "event_id": event_id}

    def force_close_terminal(self, bar_index: int | None = None) -> dict[str, Any]:
        i = len(self.close) - 1 if bar_index is None else int(bar_index)
        if i < 0:
            return {"status": "no_bars"}
        o = float(self.open[i]); sp = float(self.spread[i])
        bid, ask = o, o + sp
        st = self.st
        if st.state in (PositionState.REVERSAL.value, PositionState.MOMENTUM.value, PositionState.PENDING_FLIP.value):
            res = self._execute_exit(i, bid, ask, reason="terminal")
            return {"status": "ok", "result": res}
        return {"status": "flat"}

    def _execute_entry(self, i: int, bid: float, ask: float, action: dict[str, Any]) -> dict[str, Any]:
        st = self.st
        sig = st.original_signal_direction
        if sig is None:
            return {"status": "error", "reason": "missing_signal"}
        # Fresh engine per parent trade (matches verified run_c_series unit-capital sleeve)
        self.engine = ExecutionEngine(initial_capital=self.initial_capital, max_leverage=self.max_leverage)
        side = "long" if -sig > 0 else "short"
        price = ask if side == "long" else bid
        qty = self.initial_capital / price
        order_id = action.get("order_id") or f"P{st.current_parent_id}-E"
        self.engine.submit(Order(order_id, self.symbol, "buy" if side == "long" else "sell", qty, submitted_at=i - 1))
        fills = self.engine.execute(i, bid, ask)
        for f in fills:
            self._append_fill(f, st.current_parent_id, st.original_signal_bar, "entry", "entry", i,
                              original_sched=st.scheduled_exit_bar)
        st.actual_entry_price = float(price)
        st.position_qty = float(qty) if side == "long" else -float(qty)
        st.position_side = side
        st.entry_timestamp = str(self._stamp(i))
        st.entry_bar = i
        st.remaining_holding_bars = max(0, (st.scheduled_exit_bar - i)) if st.scheduled_exit_bar is not None else None
        st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "entry" and a.get("parent_id") == st.current_parent_id)]
        self._log_transition(_event_id(self.symbol, "fill_entry", i), i, PositionState.PENDING_ENTRY.value, PositionState.REVERSAL.value,
                             "entry_filled", parent=st.current_parent_id, side=side, qty=qty, price=price)
        return {"status": "filled", "action": "entry", "bar": i, "parent": st.current_parent_id}

    def _execute_flip(self, i: int, bid: float, ask: float, action: dict[str, Any]) -> dict[str, Any]:
        st = self.st
        parent = st.current_parent_id
        signal_bar = st.original_signal_bar
        sched = st.scheduled_exit_bar
        flip_bar = st.flip_decision_bar
        close_side = "sell" if self.engine.pos.quantity > 0 else "buy"
        close_order = f"P{parent}-X"
        self.engine.submit(Order(close_order, self.symbol, close_side, abs(self.engine.pos.quantity), submitted_at=i - 1))
        close_fills = self.engine.execute(i, bid, ask)
        post_close_equity = self.engine.state().equity
        for f in close_fills:
            self._append_fill(f, parent, signal_bar, "flip_close", "flip_close", i,
                              flip_decision_bar=flip_bar, post_close_equity=post_close_equity,
                              momentum_sizing_price=None, original_sched=sched)
        reversal_side = "long" if close_side == "sell" else "short"
        mom_side = "sell" if reversal_side == "long" else "buy"
        momentum_price = ask if mom_side == "buy" else bid
        mom_qty = post_close_equity / momentum_price
        mom_order = f"P{parent}-M"
        self.engine.submit(Order(mom_order, self.symbol, mom_side, mom_qty, submitted_at=i - 1))
        mom_fills = self.engine.execute(i, bid, ask)
        for f in mom_fills:
            self._append_fill(f, parent, signal_bar, "flip_open", "flip_open", i,
                              flip_decision_bar=flip_bar, post_close_equity=post_close_equity,
                              momentum_sizing_price=momentum_price, original_sched=sched)
        st.flip_execution_bar = i
        st.post_close_sleeve_equity = float(post_close_equity)
        st.momentum_sizing_price = float(momentum_price)
        st.position_qty = float(mom_qty) if mom_side == "buy" else -float(mom_qty)
        st.position_side = "long" if mom_side == "buy" else "short"
        st.remaining_holding_bars = max(0, (sched - i)) if sched is not None else None
        st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "flip" and a.get("parent_id") == parent)]
        self._log_transition(_event_id(self.symbol, "fill_flip", i), i, PositionState.PENDING_FLIP.value, PositionState.MOMENTUM.value,
                             "flip_executed", parent=parent, post_close_equity=post_close_equity, momentum_price=momentum_price, mom_qty=mom_qty)
        return {"status": "filled", "action": "flip", "bar": i, "parent": parent, "post_close_equity": post_close_equity}

    def _execute_exit(self, i: int, bid: float, ask: float, reason: str) -> dict[str, Any]:
        st = self.st
        parent = st.current_parent_id
        signal_bar = st.original_signal_bar
        sched = st.scheduled_exit_bar
        actual_flip_bar = st.flip_decision_bar if st.flip_execution_bar is not None else None
        actual_pce = st.post_close_sleeve_equity if st.flip_execution_bar is not None else None
        actual_mpe = st.momentum_sizing_price if st.flip_execution_bar is not None else None
        side_now = "long" if self.engine.pos.quantity > 0 else "short"
        tag = {"scheduled": "L", "terminal": "T"}.get(reason, "X")
        order_id = f"P{parent}-{tag}"
        self.engine.submit(Order(order_id, self.symbol, "sell" if side_now == "long" else "buy", abs(self.engine.pos.quantity), submitted_at=i - 1))
        exit_fills = self.engine.execute(i, bid, ask)
        for f in exit_fills:
            self._append_fill(f, parent, signal_bar, "exit", reason, i,
                              flip_decision_bar=actual_flip_bar, post_close_equity=actual_pce,
                              momentum_sizing_price=actual_mpe, original_sched=sched)
        row = {
            "symbol": self.symbol, "parent": parent,
            "signal_bar": signal_bar, "signal_date": st.original_signal_timestamp,
            "signal_z": st.signal_z,
            "initial_side": ("long" if -st.original_signal_direction > 0 else "short") if st.original_signal_direction is not None else None,
            "side": ("long" if -st.original_signal_direction > 0 else "short") if st.original_signal_direction is not None else None,
            "entry_bar": st.entry_bar, "entry_date": str(self._stamp(st.entry_bar)) if st.entry_bar is not None and st.entry_bar < len(self.dates) else None,
            "scheduled_exit_bar": sched, "original_scheduled_exit_bar": sched,
            "repeat_bar": actual_flip_bar,
            "repeat_date": str(self._stamp(actual_flip_bar)) if actual_flip_bar is not None and actual_flip_bar < len(self.dates) else None,
            "repeat_signal_id": f"{self.symbol}:{actual_flip_bar}" if actual_flip_bar is not None else None,
            "flip_decision_bar": actual_flip_bar,
            "flip_execution_bar": st.flip_execution_bar,
            "post_close_equity": actual_pce,
            "momentum_sizing_price": actual_mpe,
            "exit_bar": i, "exit_date": str(self._stamp(i)),
            "exit_reason": reason,
            "flipped": bool(st.flip_execution_bar is not None),
            "return_pct": (self.engine.state().equity - 1.0) * 100.0,
            "starting_capital": 1.0,
        }
        self.parents.append(row)
        if reason == "terminal":
            self.terminal_rows.append(row)
        from_state = st.state
        st.position_qty = 0.0
        st.position_side = None
        st.current_parent_id = None
        st.original_signal_bar = None
        st.original_signal_timestamp = None
        st.original_signal_direction = None
        st.signal_z = None
        st.regime_classification = None
        st.entry_bar = None
        st.entry_timestamp = None
        st.scheduled_exit_bar = None
        st.actual_entry_price = None
        st.flip_decision_bar = None
        st.flip_execution_bar = None
        st.post_close_sleeve_equity = None
        st.momentum_sizing_price = None
        st.remaining_holding_bars = None
        st.pending_actions = [a for a in st.pending_actions if a.get("parent_id") != parent]
        self._log_transition(_event_id(self.symbol, "fill_exit", i), i, from_state, PositionState.FLAT.value,
                             reason, parent=parent, return_pct=row["return_pct"])
        return {"status": "filled", "action": "exit", "bar": i, "parent": parent, "reason": reason}

    def feed_bar(self, row: dict[str, Any]) -> dict[str, Any]:
        """Feed a completed OHLC bar in chronological order.

        Expected row keys: bar_index, date, open, close, spread (and optional high/low).
        Optional precomputed causal values: z, er_t, vol_t (must be computed using past-only data).
        Semantics: this bar open executes decisions scheduled for this bar; this bar close
        then becomes available and may generate decisions for bar_index+1.
        """
        i = int(row["bar_index"])
        if i == len(self.close):
            self.close.append(float(row["close"]))
            self.open.append(float(row["open"]))
            self.spread.append(float(row["spread"]))
            self.dates.append(row.get("date"))
            if "er" in row:
                self.er.append(float(row["er"]) if np.isfinite(row["er"]) else np.nan)
            else:
                self.er.append(efficiency_ratio_at(np.asarray(self.close), i))
            if "vol" in row:
                self.vol.append(float(row["vol"]) if np.isfinite(row["vol"]) else np.nan)
            else:
                self.vol.append(vol_at(np.asarray(self.close), i))
            self._max_seen_bar = i
            open_res = self.on_session_open({"bar_index": i})
            close_res = self._process_close_signal(i, z_override=row.get("z"), er_t_override=row.get("er_t"), vol_t_override=row.get("vol_t"))
            return {"bar": i, "open": open_res, "close": close_res}
        elif i < len(self.close):
            return {"status": "duplicate", "bar": i}
        else:
            raise ValueError(f"out-of-order bar {i} expected {len(self.close)}")

    def _process_close_signal(self, i: int, z_override=None, er_t_override=None, vol_t_override=None) -> dict[str, Any]:
        event_id = _event_id(self.symbol, "bar_close", i)
        if event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        z = float(z_override) if z_override is not None and np.isfinite(z_override) else zscore_at(np.asarray(self.close), i)
        z_prev = zscore_at(np.asarray(self.close), i - 1) if i > 0 else np.nan
        if er_t_override is not None and vol_t_override is not None and np.isfinite(er_t_override) and np.isfinite(vol_t_override):
            er_t, vol_t = int(er_t_override), int(vol_t_override)
        else:
            er_t, vol_t = self._regime_at(i)
        sig = cross_sign(z_prev, z)
        actions = []
        st = self.st
        if sig is not None:
            if st.state == PositionState.REVERSAL.value:
                if sig == st.original_signal_direction and er_t == 2 and vol_t == 2 and (i + 1) < (st.scheduled_exit_bar or -10**9):
                    self._log_signal(i, sig, "flip", st.current_parent_id, z, er_t, vol_t)
                    st.flip_decision_bar = i
                    st.pending_actions.append(PendingAction(action="flip", reason="qualifying_repeat", due_bar=i+1,
                                                            side=None, parent_id=st.current_parent_id, signal_bar=i,
                                                            order_id=f"P{st.current_parent_id}-X").to_dict())
                    self._log_transition(event_id, i, st.state, PositionState.PENDING_FLIP.value, "qualifying_repeat", signal_bar=i)
                    actions.append({"action": "schedule_flip", "due_bar": i+1})
                elif (i + 1) == (st.scheduled_exit_bar or -10**9) and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_expiring", st.current_parent_id, z, er_t, vol_t)
                    st.parent_trade_id += 1
                    pid = st.parent_trade_id
                    st.pending_actions.append(PendingAction(action="entry_after_exit", reason="fresh_signal_after_scheduled_exit", due_bar=i+1,
                                                            side=("long" if -sig > 0 else "short"), parent_id=pid, signal_bar=i,
                                                            order_id=f"P{pid}-E").to_dict())
                    st.pending_actions[-1]["signal_z"] = float(z) if np.isfinite(z) else None
                    st.pending_actions[-1]["signal_direction"] = int(sig)
                    st.pending_actions[-1]["er_t"] = er_t
                    st.pending_actions[-1]["vol_t"] = vol_t
                    st.pending_actions[-1]["er"] = self.er[i]
                    st.pending_actions[-1]["vol"] = self.vol[i]
                    actions.append({"action": "schedule_entry_after_exit", "due_bar": i+1, "parent": pid})
                elif sig == st.original_signal_direction and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_expiring", st.current_parent_id, z, er_t, vol_t)
                elif sig == st.original_signal_direction:
                    self._log_signal(i, sig, "blocked_regime", st.current_parent_id, z, er_t, vol_t)
                else:
                    self._log_signal(i, sig, "blocked_opposite", st.current_parent_id, z, er_t, vol_t)
            elif st.state == PositionState.MOMENTUM.value:
                if (i + 1) == (st.scheduled_exit_bar or -10**9) and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_momentum_expiring", st.current_parent_id, z, er_t, vol_t)
                    st.parent_trade_id += 1
                    pid = st.parent_trade_id
                    st.pending_actions.append(PendingAction(action="entry_after_exit", reason="fresh_signal_after_scheduled_exit", due_bar=i+1,
                                                            side=("long" if -sig > 0 else "short"), parent_id=pid, signal_bar=i,
                                                            order_id=f"P{pid}-E").to_dict())
                    st.pending_actions[-1]["signal_z"] = float(z) if np.isfinite(z) else None
                    st.pending_actions[-1]["signal_direction"] = int(sig)
                    st.pending_actions[-1]["er_t"] = er_t
                    st.pending_actions[-1]["vol_t"] = vol_t
                    st.pending_actions[-1]["er"] = self.er[i]
                    st.pending_actions[-1]["vol"] = self.vol[i]
                    actions.append({"action": "schedule_entry_after_exit", "due_bar": i+1, "parent": pid})
                elif sig == st.original_signal_direction and er_t == 2 and vol_t == 2:
                    self._log_signal(i, sig, "blocked_momentum_repeat", st.current_parent_id, z, er_t, vol_t)
                elif sig == st.original_signal_direction:
                    self._log_signal(i, sig, "blocked_momentum_regime", st.current_parent_id, z, er_t, vol_t)
                else:
                    self._log_signal(i, sig, "blocked_momentum_opposite", st.current_parent_id, z, er_t, vol_t)
            elif st.state == PositionState.FLAT.value:
                if er_t == 2 and vol_t == 2:
                    st.parent_trade_id += 1
                    pid = st.parent_trade_id
                    st.current_parent_id = pid
                    st.original_signal_bar = i
                    st.original_signal_timestamp = str(self._stamp(i))
                    st.original_signal_direction = int(sig)
                    st.signal_z = float(z) if np.isfinite(z) else None
                    st.regime_classification = {"er_t": er_t, "vol_t": vol_t, "er": self.er[i], "vol": self.vol[i]}
                    st.entry_bar = i + 1
                    st.scheduled_exit_bar = i + 1 + HOLD_BARS
                    st.flip_decision_bar = None
                    st.flip_execution_bar = None
                    st.post_close_sleeve_equity = None
                    st.momentum_sizing_price = None
                    st.pending_actions.append(PendingAction(action="entry", reason="fresh_signal", due_bar=i+1,
                                                            side=("long" if -sig > 0 else "short"),
                                                            parent_id=pid, signal_bar=i,
                                                            order_id=f"P{pid}-E").to_dict())
                    self._log_signal(i, sig, "entered", pid, z, er_t, vol_t)
                    self._log_transition(event_id, i, st.state, PositionState.PENDING_ENTRY.value, "fresh_signal", signal_bar=i, due_bar=i+1)
                    actions.append({"action": "schedule_entry", "due_bar": i+1, "parent": pid})
                else:
                    self._log_signal(i, sig, "skipped_regime", None, z, er_t, vol_t)
            elif st.state in (PositionState.PENDING_ENTRY.value, PositionState.PENDING_FLIP.value, PositionState.PENDING_EXIT.value):
                self._log_signal(i, sig, "blocked_pending", st.current_parent_id, z, er_t, vol_t)
        self._mark_event(event_id, i)
        return {"status": "ok", "event_id": event_id, "bar": i, "z": z, "er_t": er_t, "vol_t": vol_t, "signal": sig, "actions": actions}


def run_strategy_c_on_series(symbol: str, rows: list[dict[str, Any]], initial_capital: float = 1.0) -> StrategyCInstrument:
    eng = StrategyCInstrument(symbol=symbol, initial_capital=initial_capital)
    for row in rows:
        eng.feed_bar(row)
    eng.force_close_terminal()
    return eng

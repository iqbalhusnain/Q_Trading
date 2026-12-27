"""Production event-driven Strategy C engine.

Canonical implementation for both historical replay and prospective operation.
Decisions are causal: only completed bars up to current event are used.
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .state import InstrumentState, PendingAction, PositionState, Transition
from .indicators import HOLD_BARS, zscore_at, efficiency_ratio_at, vol_at, causal_percentile_at, tercile, cross_sign

from qtrading.execution.engine import ExecutionEngine, Order

try:
    from scripts.strategy_execution import crossings as verified_crossings, run_c_series as verified_run_c_series
    from scripts.mr_alpha import causal_percentile as verified_causal_percentile
    from regime_alpha import tercile as verified_tercile
except Exception:
    verified_crossings = None
    verified_run_c_series = None
    verified_causal_percentile = None
    verified_tercile = None


def _event_id(symbol: str, kind: str, bar: int, seq: int = 0) -> str:
    return f"{symbol}|{kind}|{bar}|{seq}"


class StrategyCInstrument:
    """One-instrument Strategy C state machine (production)."""

    def __init__(self, symbol: str, initial_capital: float = 1.0, max_leverage: float = 1e9, account_run_id: str = "local"):
        self.symbol = symbol
        self.account_run_id = account_run_id
        self.st = InstrumentState(symbol=symbol)
        self.initial_capital = initial_capital
        self.max_leverage = max_leverage
        self.engine = ExecutionEngine(initial_capital=initial_capital, max_leverage=max_leverage)
        # completed-bar buffers only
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
        self._max_seen_bar = -1
        # pending simulated orders awaiting confirmation / idempotency
        self.pending_orders: dict[str, dict[str, Any]] = {}
        self._processed_fill_keys: list[str] = []
        self._processed_fill_payloads: dict[str, dict[str, Any]] = {}
        self._fill_seq = 0
        # pending open quote (current session, close not yet known)
        self._pending_open: dict[int, dict[str, Any]] = {}
        # accounting/incidents (durable persistence handled by DB layer; engine keeps in-memory copy)
        self.incidents: list[dict[str, Any]] = []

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
                 "engine_fills": [{
                    "fill_id": f.fill_id, "order_id": f.order_id, "timestamp": f.timestamp,
                    "symbol": f.symbol, "side": f.side, "signed_qty_delta": f.signed_qty_delta,
                    "prev_qty": f.prev_qty, "new_qty": f.new_qty, "bid": f.bid, "ask": f.ask,
                    "price": f.price, "spread": f.spread, "slippage": f.slippage,
                    "commission": f.commission, "realized_pnl": f.realized_pnl,
                    "cash_after": f.cash_after, "equity_after": f.equity_after,
                } for f in self.engine.fills],
            },
            "buffers": {
                "close": self.close, "open": self.open, "spread": self.spread,
                "dates": [str(x) for x in self.dates], "er": self.er, "vol": self.vol,
            },
            "outputs": {"fills": self.fills, "parents": self.parents, "signals": self.signals, "terminal_rows": self.terminal_rows},
            "max_seen_bar": self._max_seen_bar,
            "pending_orders": self.pending_orders,
            "processed_fill_keys": self._processed_fill_keys,
            "processed_fill_payloads": self._processed_fill_payloads,
            "fill_seq": self._fill_seq,
            "account_run_id": self.account_run_id,
            "incidents": self.incidents,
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
        from qtrading.execution.engine import Fill, AccountStatus
        self.engine.fills = []
        for row in e.get("engine_fills", []):
            self.engine.fills.append(Fill(
                fill_id=row["fill_id"], order_id=row["order_id"], timestamp=row["timestamp"],
                symbol=row["symbol"], side=row["side"], signed_qty_delta=row["signed_qty_delta"],
                prev_qty=row["prev_qty"], new_qty=row["new_qty"], bid=row["bid"], ask=row["ask"],
                price=row["price"], spread=row["spread"], slippage=row["slippage"],
                commission=row["commission"], realized_pnl=row["realized_pnl"],
                cash_after=row["cash_after"], equity_after=row["equity_after"],
            ))
        if not e.get("engine_fills") and e.get("fills_n", 0) > len(self.engine.fills):
            for i in range(len(self.engine.fills) + 1, e["fills_n"] + 1):
                self.engine.fills.append(Fill(
                    fill_id=f"F{i}", order_id="RESTORED", timestamp=-1, symbol=self.symbol,
                    side="buy", signed_qty_delta=0.0, prev_qty=0.0, new_qty=0.0,
                    bid=0.0, ask=0.0, price=0.0, spread=0.0, slippage=0.0, commission=0.0,
                    realized_pnl=0.0, cash_after=self.engine.cash, equity_after=self.engine.cash,
                ))
        self.engine.status = AccountStatus(e["status"])
        self.engine.failed_at = e.get("failed_at")
        self.engine.terminal_equity = e.get("terminal_equity")
        self.pending_orders = dict(payload.get("pending_orders", {}))
        self._processed_fill_keys = list(payload.get("processed_fill_keys", []))
        self._processed_fill_payloads = dict(payload.get("processed_fill_payloads", {}))
        self._fill_seq = int(payload.get("fill_seq", len(self.fills)))
        self.account_run_id = payload.get("account_run_id", getattr(self, "account_run_id", "local"))
        self.incidents = list(payload.get("incidents", []))

    # ----------------- helpers -----------------
    def _stamp(self, i: int):
        if i < 0:
            return None
        if i < len(self.dates):
            v = self.dates[i]
        elif i in self._pending_open and self._pending_open[i].get("date") is not None:
            v = self._pending_open[i]["date"]
        else:
            return None
        try:
            import pandas as _pd
            return str(_pd.Timestamp(v).date())
        except Exception:
            return str(v)

    def _log_transition(self, event_id: str, bar: int, from_state: str, to_state: str, reason: str, **details):
        tr = Transition(event_id=event_id, bar=bar, date=str(self._stamp(bar)) if 0 <= bar < len(self.dates) else None,
                        from_state=from_state, to_state=to_state, reason=reason, details=details)
        self.st.transition_history.append(tr.to_dict())
        self.st.state = to_state

    def _mark_event(self, event_id: str, bar: int):
        if event_id in self.st.processed_event_ids:
            return False
        self.st.processed_event_ids.append(event_id)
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

    def _fill_identity(self, *, order_id, fill_id, bar=None, side=None, qty=None, price=None, symbol=None, parent_id=None):
        # canonical identity key (stable); payload validated separately
        return "|".join([
            str(self.account_run_id),
            str(symbol or self.symbol),
            str(parent_id if parent_id is not None else ""),
            str(order_id),
            str(fill_id),
        ])

    def _account_order_id(self, local_order_id: str) -> str:
        # account-wide deterministic identity; local preserved for parity/audit
        return f"{self.symbol}|{local_order_id}"

    def _local_order_id(self, order_id: str) -> str:
        return str(order_id).split("|", 1)[-1]

    def _fill_payload(self, *, order_id, fill_id, bar, side, qty, price, symbol=None, parent_id=None):
        return {
            "account_run_id": str(self.account_run_id),
            "symbol": str(symbol or self.symbol),
            "parent_id": parent_id,
            "order_id": str(order_id),
            "fill_id": str(fill_id),
            "bar": bar,
            "side": str(side),
            "qty": float(qty) if qty is not None else None,
            "price": float(price) if price is not None else None,
        }

    def _record_incident(self, *, category: str, event_identity: str | None, order_id=None, fill_id=None,
                         parent_id=None, symbol=None, expected=None, received=None, resolution_status='recorded'):
        rec = {
            "timestamp_utc": None,
            "account_run_id": self.account_run_id,
            "event_identity": event_identity,
            "symbol": symbol or self.symbol,
            "parent_id": parent_id,
            "order_id": order_id,
            "fill_id": fill_id,
            "category": category,
            "expected": expected,
            "received": received,
            "resolution_status": resolution_status,
        }
        self.incidents.append(rec)
        return rec

    def _is_finite_positive(self, x) -> bool:
        try:
            v = float(x)
        except Exception:
            return False
        return np.isfinite(v) and v > 0

    def _validate_fill_candidate(self, *, order_id, fill_id, bar, side, qty, price, symbol=None, parent_id=None, source='external') -> tuple[bool, str | None, dict[str, Any] | None]:
        pending = self.pending_orders.get(order_id) if order_id is not None else None
        # unknown order
        if pending is None:
            # allow only if there is no record at all; completed-but-not-in-pending_orders should not happen in this engine,
            # but treat as unknown/completed-order inconsistency.
            known_completed = order_id and order_id in {x.get("order_id") for x in self.fills}
            reason = "completed_order_new_fill" if known_completed else "unknown_order_id"
            return False, reason, {"order_id": order_id}
        status = pending.get("status")
        if status == "rejected":
            return False, "rejected_order_cannot_accept_fill", {"order_id": order_id, "status": status}
        if status == "confirmed":
            # full-fill-only: completed order cannot receive a second financial fill (new identity)
            return False, "completed_order_new_fill", {"order_id": order_id, "status": status}
        if status != "pending":
            return False, "order_not_pending", {"order_id": order_id, "status": status}
        # field validation
        if symbol is not None and str(symbol) != str(pending.get("symbol", self.symbol)):
            return False, "symbol_mismatch", {"expected": pending.get("symbol"), "received": symbol}
        if side is None or str(side) not in ("buy", "sell"):
            return False, "invalid_side", {"received": side}
        if str(side) != str(pending.get("side")):
            return False, "direction_mismatch", {"expected": pending.get("side"), "received": side}
        try:
            qv = float(qty)
        except Exception:
            return False, "invalid_quantity", {"received": qty}
        if not np.isfinite(qv) or qv == 0.0:
            return False, "invalid_quantity", {"received": qty}
        # full-fill-only: magnitude must match staged order; sign must align with side
        exp_qty = float(pending.get("qty"))
        if abs(abs(qv) - abs(exp_qty)) > 1e-9:
            return False, "quantity_mismatch", {"expected": exp_qty, "received": qty}
        if str(side) == "buy" and qv < 0:
            return False, "direction_mismatch", {"expected": "buy positive qty", "received": qty}
        if str(side) == "sell" and qv > 0:
            return False, "direction_mismatch", {"expected": "sell negative qty", "received": qty}
        if not self._is_finite_positive(price):
            return False, "invalid_price", {"received": price}
        # parent validation when available
        exp_parent = pending.get("meta", {}).get("parent") if isinstance(pending.get("meta"), dict) else None
        if exp_parent is not None and parent_id is not None and int(parent_id) != int(exp_parent):
            return False, "parent_mismatch", {"expected": exp_parent, "received": parent_id}
        # basic bar validation
        if bar is None:
            return False, "missing_bar", {"received": bar}
        try:
            bi = int(bar)
        except Exception:
            return False, "invalid_bar", {"received": bar}
        if bi < 0:
            return False, "invalid_bar", {"received": bar}
        if fill_id is None or str(fill_id) == "":
            return False, "missing_fill_id", {"received": fill_id}
        return True, None, {"expected": {"symbol": pending.get("symbol"), "side": pending.get("side"), "qty": exp_qty, "parent": exp_parent, "order_id": order_id}}

    def _append_fill_row(self, f, parent: int, signal_bar: int, leg: str, reason: str, bar: int,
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
        self._fill_seq += 1
        return row

    # ----------------- indicators (causal, internal) -----------------
    def _regime_at(self, i: int) -> tuple[int, int]:
        # use only trailing window (causal) for speed; match mr_alpha.causal_percentile semantics
        start = max(0, i - 2000 + 1)
        er_arr = np.asarray(self.er[start:i + 1], dtype=float)
        vol_arr = np.asarray(self.vol[start:i + 1], dtype=float)
        def _pct(arr):
            if len(arr) == 0 or not np.isfinite(arr[-1]):
                return np.nan
            # pandas rolling min_periods counts non-NaN observations
            if np.isfinite(arr).sum() < 500:
                return np.nan
            cur = arr[-1]
            past = arr[:-1]
            # NaN comparisons are False, matching pandas raw rolling apply
            return float((cur > past).mean())
        er_pct = _pct(er_arr)
        vol_pct = _pct(vol_arr)
        er_t = tercile(er_pct)
        vol_t = tercile(vol_pct)
        if not np.isfinite(er_t) or not np.isfinite(vol_t):
            return (-1, -1)
        return int(er_t), int(vol_t)

    # ----------------- core events -----------------
    def on_bar_close(self, bar: dict[str, Any]) -> dict[str, Any]:
        """Process completed bar. Canonical signal/decision path."""
        i = int(bar["bar_index"])
        event_id = _event_id(self.symbol, "bar_close", i)
        if event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        if i != len(self.close):
            if i < len(self.close):
                return {"status": "duplicate_or_old", "event_id": event_id}
            raise ValueError(f"out-of-order bar: got {i} expected {len(self.close)} for {self.symbol}")

        # append completed bar buffers (this is the only place close becomes available)
        pending = self._pending_open.pop(i, None)
        open_v = float(bar["open"]) if "open" in bar else (float(pending["open"]) if pending else float('nan'))
        spread_v = float(bar["spread"]) if "spread" in bar else (float(pending["spread"]) if pending else float('nan'))
        date_v = bar.get("date") if bar.get("date") is not None else (pending.get("date") if pending else None)
        self.close.append(float(bar["close"]))
        self.open.append(open_v)
        self.spread.append(spread_v)
        self.dates.append(date_v)
        # store er/vol for completed close i (causal)
        # The longest price dependency is ER(96), including the lagged close.
        prices = np.asarray(self.close[-97:])
        j = len(prices) - 1
        self.er.append(efficiency_ratio_at(prices, j))
        self.vol.append(vol_at(prices, j))
        self._max_seen_bar = i

        # canonical indicator computation (no external override required)
        z = zscore_at(prices, j)
        z_prev = zscore_at(prices, j - 1) if i > 0 else np.nan
        er_t, vol_t = self._regime_at(i)
        sig = cross_sign(z_prev, z)

        actions = self._decide_from_signal(i=i, z=z, er_t=er_t, vol_t=vol_t, sig=sig, event_id=event_id)
        self._mark_event(event_id, i)
        return {"status": "ok", "event_id": event_id, "bar": i, "z": z, "er_t": er_t, "vol_t": vol_t, "signal": sig, "actions": actions}

    def _decide_from_signal(self, i: int, z: float, er_t: int, vol_t: int, sig: int | None, event_id: str) -> list[dict[str, Any]]:
        actions: list[dict[str, Any]] = []
        st = self.st
        if sig is None:
            return actions
        if st.state == PositionState.REVERSAL.value:
            if sig == st.original_signal_direction and er_t == 2 and vol_t == 2 and (i + 1) < (st.scheduled_exit_bar or -10**9):
                self._log_signal(i, sig, "flip", st.current_parent_id, z, er_t, vol_t)
                st.flip_decision_bar = i
                st.pending_actions.append(PendingAction(action="flip", reason="qualifying_repeat", due_bar=i+1,
                                                        side=None, parent_id=st.current_parent_id, signal_bar=i,
                                                        order_id=self._account_order_id(f"P{st.current_parent_id}-X")).to_dict())
                self._log_transition(event_id, i, st.state, PositionState.PENDING_FLIP.value, "qualifying_repeat", signal_bar=i)
                actions.append({"action": "schedule_flip", "due_bar": i+1})
            elif (i + 1) == (st.scheduled_exit_bar or -10**9) and er_t == 2 and vol_t == 2:
                self._log_signal(i, sig, "blocked_expiring", st.current_parent_id, z, er_t, vol_t)
                st.parent_trade_id += 1
                pid = st.parent_trade_id
                st.pending_actions.append(PendingAction(action="entry_after_exit", reason="fresh_signal_after_scheduled_exit", due_bar=i+1,
                                                        side=("long" if -sig > 0 else "short"), parent_id=pid, signal_bar=i,
                                                        order_id=self._account_order_id(f"P{pid}-E")).to_dict())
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
                                                        order_id=self._account_order_id(f"P{pid}-E")).to_dict())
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
                                                        order_id=self._account_order_id(f"P{pid}-E")).to_dict())
                self._log_signal(i, sig, "entered", pid, z, er_t, vol_t)
                self._log_transition(event_id, i, st.state, PositionState.PENDING_ENTRY.value, "fresh_signal", signal_bar=i, due_bar=i+1)
                actions.append({"action": "schedule_entry", "due_bar": i+1, "parent": pid})
            else:
                self._log_signal(i, sig, "skipped_regime", None, z, er_t, vol_t)
        elif st.state in (PositionState.PENDING_ENTRY.value, PositionState.PENDING_FLIP.value, PositionState.PENDING_EXIT.value):
            self._log_signal(i, sig, "blocked_pending", st.current_parent_id, z, er_t, vol_t)
        return actions

    def on_session_open(self, bar: dict[str, Any]) -> dict[str, Any]:
        """Process session open quote for bar_index. Does NOT require current-session close."""
        i = int(bar["bar_index"])
        event_id = _event_id(self.symbol, "session_open", i)
        if event_id in self.st.processed_event_ids:
            return {"status": "duplicate", "event_id": event_id}
        # opening quote must be provided directly (or already known from completed buffer for historical replay)
        if "open" in bar:
            o = float(bar["open"])
        elif i < len(self.open):
            o = float(self.open[i])
        else:
            raise ValueError(f"session_open missing open quote for {self.symbol} bar {i}")
        if "spread" in bar:
            sp = float(bar["spread"])
        elif i < len(self.spread):
            sp = float(self.spread[i])
        else:
            raise ValueError(f"session_open missing spread for {self.symbol} bar {i}")
        if "bid" in bar and "ask" in bar:
            bid, ask = float(bar["bid"]), float(bar["ask"])
        else:
            bid, ask = o, o + sp
        # store pending open/date for this bar (close not yet known)
        if i == len(self.close):
            self._pending_open[i] = {"open": o, "spread": sp, "date": bar.get("date")}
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

        # 4. post-exit fresh entry (boundary b+20)
        if st.state == PositionState.FLAT.value:
            acts = [a for a in st.pending_actions if a.get("action") == "entry_after_exit" and a.get("due_bar") == i]
            if acts:
                act = acts[0]
                st.pending_actions = [a for a in st.pending_actions if not (a.get("action") == "entry_after_exit" and a.get("due_bar") == i)]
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
                self._log_transition(_event_id(self.symbol, "post_exit_entry", i), i, PositionState.FLAT.value, PositionState.PENDING_ENTRY.value,
                                     "fresh_signal_after_scheduled_exit", signal_bar=act.get("signal_bar"), due_bar=i)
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
        # Confirm an execution fill (synchronous sim or external). Idempotent.
        identity = self._fill_identity(
            order_id=fill.get("order_id"), fill_id=fill.get("fill_id"),
            symbol=fill.get("symbol", self.symbol), parent_id=fill.get("parent_id")
        )
        payload = self._fill_payload(
            order_id=fill.get("order_id"), fill_id=fill.get("fill_id"), bar=fill.get("bar"),
            side=fill.get("side"), qty=fill.get("qty"), price=fill.get("price"),
            symbol=fill.get("symbol", self.symbol), parent_id=fill.get("parent_id")
        )
        legacy = str(fill.get("event_id") or f"{fill.get('order_id')}|{fill.get('fill_id')}|{fill.get('bar')}")
        # identical duplicate = no-op
        if identity in self._processed_fill_payloads:
            prev = self._processed_fill_payloads.get(identity)
            if prev is not None and prev.get("payload") != payload:
                self._record_incident(category="conflicting_fill_identity", event_identity=identity,
                                      order_id=fill.get('order_id'), fill_id=fill.get('fill_id'),
                                      parent_id=fill.get('parent_id'), symbol=fill.get('symbol', self.symbol),
                                      expected=prev.get('payload'), received=payload, resolution_status='rejected')
                return {"status": "rejected", "reason": "conflicting_fill_identity", "identity": identity}
            return {"status": "duplicate", "identity": identity}
        order_id = fill.get("order_id")
        ok, reason, details = self._validate_fill_candidate(
            order_id=order_id, fill_id=fill.get("fill_id"), bar=fill.get("bar"), side=fill.get("side"),
            qty=fill.get("qty"), price=fill.get("price"), symbol=fill.get("symbol", self.symbol),
            parent_id=fill.get("parent_id"), source='external')
        if not ok:
            self._record_incident(category=reason or "invalid_fill", event_identity=identity,
                                  order_id=order_id, fill_id=fill.get("fill_id"), parent_id=fill.get('parent_id'),
                                  symbol=fill.get('symbol', self.symbol), expected=(details or {}).get('expected'),
                                  received=payload, resolution_status='rejected')
            # record rejected identity for idempotent redelivery detection (no financial effect)
            self._processed_fill_keys.append(legacy)
            self._processed_fill_payloads[identity] = {"payload": payload, "status": "rejected", "reason": reason}
            if len(self._processed_fill_keys) > 10000:
                self._processed_fill_keys = self._processed_fill_keys[-5000:]
            return {"status": "rejected", "reason": reason, "identity": identity, "details": details}
        # confirmed valid fill for pending order
        if order_id in self.pending_orders:
            self.pending_orders[order_id]["status"] = "confirmed"
            self.pending_orders[order_id]["confirmed_fill"] = fill
            self.pending_orders[order_id]["fill_id"] = fill.get("fill_id")
        self._processed_fill_keys.append(legacy)
        self._processed_fill_payloads[identity] = {"payload": payload, "status": "confirmed"}
        if len(self._processed_fill_keys) > 10000:
            self._processed_fill_keys = self._processed_fill_keys[-5000:]
        return {"status": "ok", "identity": identity}

    def _stage_order(self, order_id: str, symbol: str, side: str, qty: float, bar: int, meta: dict[str, Any]) -> dict[str, Any]:
        if order_id in self.pending_orders and self.pending_orders[order_id].get("status") == "pending":
            return {"status": "duplicate", "order_id": order_id}
        order = {"order_id": order_id, "symbol": symbol, "side": side, "qty": qty, "bar": bar, "status": "pending", "meta": meta}
        self.pending_orders[order_id] = order
        return {"status": "staged", "order": order}

    def _simulate_execute(self, order_id: str, symbol: str, side: str, qty: float, bar: int, bid: float, ask: float):
        self.engine.submit(Order(order_id, symbol, side, qty, submitted_at=bar - 1))
        fills = self.engine.execute(bar, bid, ask)
        return fills

    def _confirm_sim_fill(self, f, parent: int, signal_bar: int, leg: str, reason: str, bar: int,
                          flip_decision_bar=None, post_close_equity=None, momentum_sizing_price=None, original_sched=None):
        identity = self._fill_identity(order_id=f.order_id, fill_id=f.fill_id, symbol=f.symbol, parent_id=parent)
        payload = self._fill_payload(order_id=f.order_id, fill_id=f.fill_id, bar=bar, side=f.side,
                                     qty=f.signed_qty_delta, price=f.price, symbol=f.symbol, parent_id=parent)
        if identity in self._processed_fill_payloads:
            prev = self._processed_fill_payloads[identity]
            if prev.get("payload") != payload:
                self._record_incident(category="conflicting_fill_identity", event_identity=identity,
                                      order_id=f.order_id, fill_id=f.fill_id, parent_id=parent, symbol=f.symbol,
                                      expected=prev.get("payload"), received=payload, resolution_status='rejected')
                return {"status": "rejected", "reason": "conflicting_fill_identity", "identity": identity}
            return None
        ok, vreason, details = self._validate_fill_candidate(
            order_id=f.order_id, fill_id=f.fill_id, bar=bar, side=f.side, qty=f.signed_qty_delta, price=f.price,
            symbol=f.symbol, parent_id=parent, source='sim')
        if not ok:
            self._record_incident(category=vreason or "invalid_fill", event_identity=identity,
                                  order_id=f.order_id, fill_id=f.fill_id, parent_id=parent, symbol=f.symbol,
                                  expected=(details or {}).get('expected'), received=payload, resolution_status='rejected')
            return {"status": "rejected", "reason": vreason, "identity": identity, "details": details}
        if f.order_id in self.pending_orders:
            self.pending_orders[f.order_id]["status"] = "confirmed"
            self.pending_orders[f.order_id]["fill_id"] = f.fill_id
        self._processed_fill_keys.append(identity)
        self._processed_fill_payloads[identity] = {"payload": payload, "status": "confirmed", "leg": leg, "reason": reason}
        if len(self._processed_fill_keys) > 10000:
            self._processed_fill_keys = self._processed_fill_keys[-5000:]
        return self._append_fill_row(f, parent, signal_bar, leg, reason, bar,
                                     flip_decision_bar=flip_decision_bar, post_close_equity=post_close_equity,
                                     momentum_sizing_price=momentum_sizing_price, original_sched=original_sched)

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
        self.engine = ExecutionEngine(initial_capital=self.initial_capital, max_leverage=self.max_leverage)
        side = "long" if -sig > 0 else "short"
        price = ask if side == "long" else bid
        qty = self.initial_capital / price
        order_id = action.get("order_id") or self._account_order_id(f"P{st.current_parent_id}-E")
        staged = self._stage_order(order_id, self.symbol, "buy" if side == "long" else "sell", qty, i,
                                   {"action":"entry","parent":st.current_parent_id})
        if staged.get("status") == "duplicate":
            return {"status": "duplicate", "action": "entry", "bar": i}
        try:
            fills = self._simulate_execute(order_id, self.symbol, "buy" if side == "long" else "sell", qty, i, bid, ask)
        except Exception as e:
            self.pending_orders[order_id]["status"] = "rejected"
            self.pending_orders[order_id]["error"] = str(e)
            self._log_transition(_event_id(self.symbol, "reject_entry", i), i, PositionState.PENDING_ENTRY.value, PositionState.FLAT.value,
                                 "entry_rejected", error=str(e), parent=st.current_parent_id)
            st.pending_actions = [a for a in st.pending_actions if not (a.get("parent_id") == st.current_parent_id)]
            st.current_parent_id = None
            st.state = PositionState.FLAT.value
            return {"status": "rejected", "action": "entry", "reason": str(e)}
        if not fills:
            self.pending_orders[order_id]["status"] = "rejected"
            return {"status": "rejected", "action": "entry", "reason": "no_fill"}
        for f in fills:
            self._confirm_sim_fill(f, st.current_parent_id, st.original_signal_bar, "entry", "entry", i,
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
        close_order = self._account_order_id(f"P{parent}-X")
        mom_order = self._account_order_id(f"P{parent}-M")
        close_confirmed = self.pending_orders.get(close_order, {}).get("status") == "confirmed"
        mom_confirmed = self.pending_orders.get(mom_order, {}).get("status") == "confirmed"
        if mom_confirmed:
            return {"status": "duplicate", "action": "flip", "bar": i}
        if close_confirmed:
            # recovery: reversal already closed, momentum not yet confirmed
            post_close_equity = self.engine.state().equity
            # infer original reversal side from flip direction/signal: original side is -signal_direction
            original_side = "long" if -(st.original_signal_direction or 0) > 0 else "short"
            mom_side = "sell" if original_side == "long" else "buy"
        else:
            close_side = "sell" if self.engine.pos.quantity > 0 else "buy"
            staged = self._stage_order(close_order, self.symbol, close_side, abs(self.engine.pos.quantity), i,
                                       {"action":"flip_close","parent":parent})
            if staged.get("status") == "duplicate":
                return {"status": "duplicate", "action": "flip", "bar": i}
            try:
                close_fills = self._simulate_execute(close_order, self.symbol, close_side, abs(self.engine.pos.quantity), i, bid, ask)
            except Exception as e:
                self.pending_orders[close_order]["status"] = "rejected"
                return {"status": "rejected", "action": "flip_close", "reason": str(e)}
            if not close_fills:
                self.pending_orders[close_order]["status"] = "rejected"
                return {"status": "rejected", "action": "flip_close", "reason": "no_fill"}
            post_close_equity = self.engine.state().equity
            for f in close_fills:
                self._confirm_sim_fill(f, parent, signal_bar, "flip_close", "flip_close", i,
                                       flip_decision_bar=flip_bar, post_close_equity=post_close_equity,
                                       momentum_sizing_price=None, original_sched=sched)
            original_side = "long" if close_side == "sell" else "short"
            mom_side = "sell" if original_side == "long" else "buy"
        # momentum only after confirmed close
        momentum_price = ask if mom_side == "buy" else bid
        mom_qty = post_close_equity / momentum_price
        mom_order = self._account_order_id(f"P{parent}-M")
        staged2 = self._stage_order(mom_order, self.symbol, mom_side, mom_qty, i,
                                    {"action":"flip_open","parent":parent, "post_close_equity": post_close_equity})
        if staged2.get("status") == "duplicate":
            return {"status": "duplicate", "action": "flip_open", "bar": i}
        try:
            mom_fills = self._simulate_execute(mom_order, self.symbol, mom_side, mom_qty, i, bid, ask)
        except Exception as e:
            self.pending_orders[mom_order]["status"] = "rejected"
            self._log_transition(_event_id(self.symbol, "flip_open_reject", i), i, PositionState.PENDING_FLIP.value, PositionState.FLAT.value,
                                 "momentum_open_rejected", parent=parent, error=str(e))
            st.state = PositionState.FLAT.value
            return {"status": "rejected", "action": "flip_open", "reason": str(e)}
        if not mom_fills:
            self.pending_orders[mom_order]["status"] = "rejected"
            self._log_transition(_event_id(self.symbol, "flip_open_reject", i), i, PositionState.PENDING_FLIP.value, PositionState.FLAT.value,
                                 "momentum_open_no_fill", parent=parent)
            st.state = PositionState.FLAT.value
            return {"status": "rejected", "action": "flip_open", "reason": "no_fill"}
        for f in mom_fills:
            self._confirm_sim_fill(f, parent, signal_bar, "flip_open", "flip_open", i,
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
        order_id = self._account_order_id(f"P{parent}-{tag}")
        staged = self._stage_order(order_id, self.symbol, "sell" if side_now == "long" else "buy", abs(self.engine.pos.quantity), i,
                                   {"action":"exit","parent":parent,"reason":reason})
        if staged.get("status") == "duplicate":
            return {"status": "duplicate", "action": "exit", "bar": i}
        try:
            exit_fills = self._simulate_execute(order_id, self.symbol, "sell" if side_now == "long" else "buy", abs(self.engine.pos.quantity), i, bid, ask)
        except Exception as e:
            self.pending_orders[order_id]["status"] = "rejected"
            return {"status": "rejected", "action": "exit", "reason": str(e)}
        if not exit_fills:
            self.pending_orders[order_id]["status"] = "rejected"
            return {"status": "rejected", "action": "exit", "reason": "no_fill"}
        for f in exit_fills:
            self._confirm_sim_fill(f, parent, signal_bar, "exit", reason, i,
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
        # Feed a completed OHLC bar in chronological order.
        # Uses production event interface: session_open (quote only) then bar_close (completed bar).
        i = int(row["bar_index"])
        if i < len(self.close):
            return {"status": "duplicate", "bar": i}
        if i > len(self.close):
            raise ValueError(f"out-of-order bar {i} expected {len(self.close)}")
        open_res = self.on_session_open({"bar_index": i, "open": float(row["open"]), "spread": float(row["spread"]), "date": row.get("date")})
        close_res = self.on_bar_close({"bar_index": i, "date": row.get("date"), "open": float(row["open"]), "close": float(row["close"]), "spread": float(row["spread"])})
        return {"bar": i, "open": open_res, "close": close_res}


def run_strategy_c_on_series(symbol: str, rows: list[dict[str, Any]], initial_capital: float = 1.0) -> StrategyCInstrument:
    eng = StrategyCInstrument(symbol=symbol, initial_capital=initial_capital)
    for row in rows:
        eng.feed_bar(row)
    eng.force_close_terminal()
    return eng

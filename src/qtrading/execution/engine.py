"""Reusable single-instrument execution and accounting engine.

Conventions
-----------
* OHLC prices are bid prices; ask = bid + spread.
* Buys execute at ask + adverse slippage; sells at bid - adverse slippage.
* Margined account (account currency = quote currency): ``cash`` is the
  initial capital plus realized execution-price P&L minus commissions and
  fees. Open positions do not debit their full notional.
* Equity is liquidation value: longs marked at bid, shorts at ask.
* ``gross_exposure = |quantity| * price * multiplier``; the account may not
  exceed ``max_leverage * equity``.
* The identity ``equity = initial capital + realized + unrealized - fees``
  holds by construction; embedded spread costs are part of the execution
  prices and are never subtracted from equity a second time.

The engine is strategy-independent: strategies submit orders, the engine
decides how they execute and how the account is kept.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class AccountStatus(str, Enum):
    ACTIVE = "active"
    FAILED = "failed"


def validate_price(value: float, name: str = "price") -> float:
    if value is None or not math.isfinite(value) or value <= 0:
        raise ValueError(f"invalid {name}: {value!r}")
    return float(value)


def validate_spread(value: float) -> float:
    if value is None or not math.isfinite(value) or value < 0:
        raise ValueError(f"invalid spread: {value!r}")
    return float(value)


def validate_quantity(value: float) -> float:
    if value is None or not math.isfinite(value) or value <= 0:
        raise ValueError(f"invalid quantity: {value!r}")
    return float(value)


@dataclass(frozen=True)
class Order:
    order_id: str
    symbol: str
    side: str                  # "buy" | "sell"
    quantity: float
    submitted_at: object = None
    reason: str = "signal"

    def __post_init__(self):
        validate_quantity(self.quantity)
        if self.side not in ("buy", "sell"):
            raise ValueError(f"invalid side: {self.side!r}")


@dataclass
class Fill:
    fill_id: str
    order_id: str
    timestamp: object
    symbol: str
    side: str
    signed_qty_delta: float
    prev_qty: float
    new_qty: float
    bid: float
    ask: float
    price: float
    spread: float
    slippage: float
    commission: float
    realized_pnl: float
    cash_after: float
    equity_after: float
    reason: str = "signal"
    position_id: int = 0


@dataclass
class Position:
    symbol: str = ""
    quantity: float = 0.0
    avg_entry: float = 0.0
    position_id: int = 0


@dataclass
class AccountState:
    status: AccountStatus
    cash: float
    realized: float
    unrealized: float
    equity: float
    gross_exposure: float
    net_exposure: float
    fees: float
    failed_at: object = None


@dataclass
class ExecutionEngine:
    initial_capital: float = 100_000.0
    multiplier: float = 1.0
    commission_per_unit: float = 0.0
    max_leverage: float = 30.0
    slippage_frac: float = 0.0        # extra slippage as a fraction of the spread

    cash: float = field(init=False)
    realized: float = field(init=False)
    fees: float = field(init=False)
    pos: Position = field(init=False)
    status: AccountStatus = field(init=False)
    failed_at: object = field(init=False, default=None)
    terminal_equity: Optional[float] = field(init=False, default=None)
    fills: list = field(init=False, default_factory=list)
    pending: dict = field(init=False, default_factory=dict)
    seen_orders: set = field(init=False, default_factory=set)
    rejections: list = field(init=False, default_factory=list)
    expired: list = field(init=False, default_factory=list)
    last_bid: Optional[float] = field(init=False, default=None)
    last_ask: Optional[float] = field(init=False, default=None)

    def __post_init__(self):
        validate_price(self.initial_capital, "initial capital")
        if self.multiplier <= 0:
            raise ValueError("multiplier must be positive")
        self.cash = float(self.initial_capital)
        self.realized = 0.0
        self.fees = 0.0
        self.pos = Position()
        self.status = AccountStatus.ACTIVE

    # -- orders ------------------------------------------------------------
    def submit(self, order: Order):
        if self.status == AccountStatus.FAILED:
            raise RuntimeError("account has failed: orders are rejected")
        if order.order_id in self.seen_orders:
            raise ValueError(f"duplicate order id: {order.order_id}")
        if order.symbol != self.pos.symbol and self.pos.symbol:
            raise ValueError("the single-instrument engine trades one symbol")
        self.pos.symbol = order.symbol
        self.seen_orders.add(order.order_id)
        self.pending[order.order_id] = order

    def cancel(self, order_id: str):
        self.pending.pop(order_id, None)

    # -- valuation ----------------------------------------------------------
    def mark(self, bid: float, ask: float, timestamp=None) -> float:
        """Record quotes, enforce insolvency and return liquidation-value equity.

        The failure policy applies on every valuation (open marks, close marks,
        fills): equity <= 0 fails the account, freezes the terminal equity and
        cancels pending orders. Subsequent marks return the frozen value.
        """
        validate_price(bid, "bid")
        validate_price(ask, "ask")
        if ask < bid:
            raise ValueError("ask below bid")
        self.last_bid, self.last_ask = bid, ask
        if self.status == AccountStatus.FAILED:
            return self.terminal_equity
        equity = self._equity(bid, ask)
        if equity <= 0:
            self._fail(timestamp, equity)
            return self.terminal_equity
        return equity

    def _unrealized(self, bid, ask):
        q = self.pos.quantity
        if q > 0:
            return q * (bid - self.pos.avg_entry) * self.multiplier
        if q < 0:
            return abs(q) * (self.pos.avg_entry - ask) * self.multiplier
        return 0.0

    def _equity(self, bid, ask):
        return self.cash + self._unrealized(bid, ask)

    def state(self) -> AccountState:
        bid = self.last_bid or self.pos.avg_entry
        ask = self.last_ask or bid
        if self.status == AccountStatus.FAILED:
            equity = self.terminal_equity
            unreal = equity - self.cash  # keeps equity = cash + unrealized
        else:
            equity = self._equity(bid, ask)
            unreal = self._unrealized(bid, ask)
        return AccountState(self.status, self.cash, self.realized, unreal, equity,
                            abs(self.pos.quantity) * bid * self.multiplier,
                            self.pos.quantity * bid * self.multiplier, self.fees,
                            self.failed_at)

    # -- execution ----------------------------------------------------------
    def execute(self, timestamp, bid: float, ask: float):
        """Execute pending market orders at this bar's quotes.

        Per-order processing: each order is removed from pending before it is
        attempted, a rejection is recorded and re-raised, and earlier fills of
        the batch stand. Marking first means a gap that exhausts equity is
        recognized before any discretionary order executes.
        """
        validate_price(bid, "bid")
        validate_price(ask, "ask")
        if ask < bid:
            raise ValueError("ask below bid")
        self.mark(bid, ask, timestamp)
        if self.status == AccountStatus.FAILED:
            self.pending.clear()
            return []
        new_fills = []
        for oid in sorted(self.pending):
            order = self.pending[oid]
            try:
                if order.submitted_at is not None and timestamp is not None \
                        and order.submitted_at >= timestamp:
                    raise ValueError("order cannot execute on or before its submission bar")
                fill = self._fill(order, timestamp, bid, ask)
            except Exception as exc:
                self.pending.pop(oid, None)
                self.rejections.append({"order_id": oid, "reason": str(exc),
                                        "timestamp": timestamp})
                raise
            self.pending.pop(oid, None)
            new_fills.append(fill)
        return new_fills

    def _fill(self, order, timestamp, bid, ask):
        spread = ask - bid
        slip = self.slippage_frac * spread
        price = ask + slip if order.side == "buy" else bid - slip
        validate_price(price, "execution price")
        delta = order.quantity if order.side == "buy" else -order.quantity
        prev = self.pos.quantity
        new = prev + delta
        avg = self.pos.avg_entry
        realized = 0.0
        if prev != 0 and ((prev > 0) != (new > 0) or abs(new) < abs(prev)):
            closing = min(abs(prev), abs(delta))
            realized = (closing * (price - avg) if prev > 0 else closing * (avg - price))
        if new == 0:
            avg_new = 0.0
        elif prev == 0 or (prev > 0) != (new > 0):
            avg_new = price
        elif abs(new) > abs(prev):
            avg_new = (avg * abs(prev) + price * abs(delta)) / abs(new)
        else:
            avg_new = avg
        commission = self.commission_per_unit * abs(delta)
        realized_m = realized * self.multiplier
        # proposed post-fill state, fully computed before any mutation
        cash_after = self.cash + realized_m - commission
        unreal = (new * (bid - avg_new) if new > 0
                  else abs(new) * (avg_new - ask) if new < 0 else 0.0) * self.multiplier
        equity_after = cash_after + unreal
        increasing = abs(new) > abs(prev)
        if increasing and abs(new) * price * self.multiplier > self.max_leverage * max(equity_after, 1e-12):
            raise ValueError("leverage limit exceeded")

        self.realized += realized_m
        self.cash = cash_after
        self.fees += commission
        self.pos.quantity = new
        self.pos.avg_entry = avg_new
        if new != 0 and prev == 0:
            self.pos.position_id += 1
        fill = Fill(fill_id=f"F{len(self.fills) + 1}", order_id=order.order_id,
                    timestamp=timestamp, symbol=order.symbol, side=order.side,
                    signed_qty_delta=delta, prev_qty=prev, new_qty=new, bid=bid,
                    ask=ask, price=price, spread=spread, slippage=slip * abs(delta),
                    commission=commission, realized_pnl=realized_m,
                    cash_after=self.cash, equity_after=equity_after,
                    reason=order.reason, position_id=self.pos.position_id)
        self.fills.append(fill)
        if equity_after <= 0:
            self._fail(timestamp, equity_after)
        return fill

    def _fail(self, timestamp, equity):
        self.status = AccountStatus.FAILED
        self.failed_at = timestamp
        self.terminal_equity = min(equity, 0.0)
        self.pending.clear()

    def liquidate(self, timestamp, bid, ask, reason="end_of_data"):
        """Close any open position at the given quotes (idempotent)."""
        if self.status == AccountStatus.FAILED or self.pos.quantity == 0:
            return []
        order = Order(f"LIQ-P{self.pos.position_id}", self.pos.symbol,
                      "sell" if self.pos.quantity > 0 else "buy",
                      abs(self.pos.quantity), submitted_at=None, reason=reason)
        if order.order_id in self.seen_orders:
            return []
        self.seen_orders.add(order.order_id)
        self.pending[order.order_id] = order
        return self.execute(timestamp, bid, ask)

    def expire_pending(self, reason="expired"):
        """Cancel every pending order, recording why."""
        for oid in sorted(self.pending):
            self.expired.append({"order_id": oid, "reason": reason})
        self.pending.clear()


class ChronologicalRunner:
    """Minimal next-open runner: decisions at a completed bar, fills at the next.

    ``on_bar(engine, timestamp, bar)`` is called after execution with the
    completed bar; it may submit orders which execute at the next bar's
    quotes. The final bar liquidates any open position.
    """

    def __init__(self, engine: ExecutionEngine, on_bar):
        self.engine = engine
        self.on_bar = on_bar

    def run(self, bars):
        """bars: iterable of dicts with timestamp, open, high, low, close, spread.

        Event order per bar: execute earlier orders at the open, mark at the
        close, then call ``on_bar`` with the completed bar. Orders submitted by
        the callback are first eligible at a later open. On the final bar any
        pending order is expired and an open position is liquidated exactly
        once at the final close quotes.
        """
        prev = None
        for bar in bars:
            bid, ask = bar["open"], bar["open"] + bar["spread"]
            if prev is not None:
                self.engine.execute(bar["timestamp"], bid, ask)
                self.engine.mark(bar["close"], bar["close"] + bar["spread"], bar["timestamp"])
            if self.engine.status != AccountStatus.FAILED:
                self.on_bar(self.engine, bar["timestamp"], bar)
            prev = bar
        if prev is not None:
            self.engine.expire_pending("expired_at_end_of_data")
            if self.engine.pos.quantity != 0 and self.engine.status != AccountStatus.FAILED:
                self.engine.liquidate(prev["timestamp"], prev["close"],
                                      prev["close"] + prev["spread"])
        return self.engine

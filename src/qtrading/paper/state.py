"""Strategy C state machine types."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class PositionState(str, Enum):
    FLAT = "FLAT"
    PENDING_ENTRY = "PENDING_ENTRY"
    REVERSAL = "REVERSAL"
    PENDING_FLIP = "PENDING_FLIP"
    MOMENTUM = "MOMENTUM"
    PENDING_EXIT = "PENDING_EXIT"
    CLOSED = "CLOSED"  # terminal marker for a completed parent; instrument returns to FLAT for next parent


@dataclass
class PendingAction:
    action: str  # entry|flip_close|flip_open|exit|liquidate
    reason: str
    due_bar: int
    side: str | None = None
    qty: float | None = None
    parent_id: int | None = None
    signal_bar: int | None = None
    order_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "PendingAction":
        return PendingAction(**d)


@dataclass
class Transition:
    event_id: str
    bar: int
    date: str | None
    from_state: str
    to_state: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Transition":
        return Transition(**d)


@dataclass
class InstrumentState:
    symbol: str
    state: str = PositionState.FLAT.value
    last_processed_completed_bar: int = -1
    last_processed_event_id: str | None = None
    processed_event_ids: list[str] = field(default_factory=list)
    parent_trade_id: int = 0
    current_parent_id: int | None = None
    original_signal_bar: int | None = None
    original_signal_timestamp: str | None = None
    original_signal_direction: int | None = None  # sign of z crossing: -1 (downward through -2) or +1
    signal_z: float | None = None
    regime_classification: dict[str, Any] | None = None
    entry_bar: int | None = None
    entry_timestamp: str | None = None
    scheduled_exit_bar: int | None = None
    actual_entry_price: float | None = None
    position_qty: float = 0.0
    position_side: str | None = None  # long|short
    initial_allocated_sleeve_capital: float = 1.0
    flip_decision_bar: int | None = None
    flip_execution_bar: int | None = None
    post_close_sleeve_equity: float | None = None
    momentum_sizing_price: float | None = None
    remaining_holding_bars: int | None = None
    pending_actions: list[dict[str, Any]] = field(default_factory=list)
    transition_history: list[dict[str, Any]] = field(default_factory=list)
    # execution bookkeeping
    reversal_qty: float = 0.0
    last_fill_bar: int | None = None
    last_fill_price: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "InstrumentState":
        st = InstrumentState(symbol=d["symbol"])
        for k, v in d.items():
            setattr(st, k, v)
        return st

"""Order management helpers (3C.2)."""
from __future__ import annotations

from dataclasses import dataclass


def account_order_id(symbol: str, local_order_id: str) -> str:
    """Deterministic account-wide order identifier (collision-safe across instruments)."""
    return f"{symbol}|{local_order_id}"


def local_order_id_from(order_id: str) -> str:
    return str(order_id).split("|", 1)[-1]


@dataclass
class OrderIntent:
    account_run_id: str
    symbol: str
    parent_id: int | None
    local_order_id: str
    side: str
    qty: float
    bar: int | None
    action: str
    reason: str = ""

    @property
    def order_id(self) -> str:
        return account_order_id(self.symbol, self.local_order_id)

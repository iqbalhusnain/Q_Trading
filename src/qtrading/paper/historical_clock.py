"""Historical clock/market-data adapter for Strategy C replay.

Streams completed D1 bars chronologically to the production engine.
The engine only receives information available at that moment.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Iterator

import numpy as np
import pandas as pd


@dataclass
class BarEvent:
    kind: str  # completed_bar
    symbol: str
    bar_index: int
    date: Any
    open: float
    high: float
    low: float
    close: float
    spread: float

    def as_row(self) -> dict[str, Any]:
        return {
            "bar_index": self.bar_index,
            "date": self.date,
            "open": float(self.open),
            "high": float(self.high),
            "low": float(self.low),
            "close": float(self.close),
            "spread": float(self.spread),
        }


def iter_symbol_bars(symbol: str, d: dict[str, Any]) -> Iterator[BarEvent]:
    n = len(d["close"])
    dates = d["dates"]
    opens = d["open"]
    highs = d.get("high")
    lows = d.get("low")
    closes = d["close"]
    spreads = d["spread"]
    for i in range(n):
        yield BarEvent(
            kind="completed_bar",
            symbol=symbol,
            bar_index=i,
            date=dates.iloc[i] if hasattr(dates, "iloc") else dates[i],
            open=float(opens[i]),
            high=float(highs[i]) if highs is not None else float(opens[i]),
            low=float(lows[i]) if lows is not None else float(opens[i]),
            close=float(closes[i]),
            spread=float(spreads[i]),
        )


def load_symbol_series(symbol: str) -> dict[str, Any]:
    """Load one symbol using verified data loader (causal raw data source, not decisions)."""
    from scripts.mr_alpha import load_all
    data = load_all()
    if symbol not in data:
        raise KeyError(symbol)
    return data[symbol]

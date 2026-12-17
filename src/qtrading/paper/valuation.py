"""FX conversion and mark valuation for the persistent paper account (3C.2)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .database import transaction, utc_now


@dataclass(frozen=True)
class FxObservation:
    symbol: str
    quote: str
    rate: float
    source_symbol: str
    source_date: str | None
    source_price: float
    direction: str  # identity|direct|inverse
    carried: bool
    mode: str  # decision|mark
    observation_ts: str | None = None


def _is_finite_positive(x: Any) -> bool:
    try:
        v = float(x)
    except Exception:
        return False
    return v == v and abs(v) != float("inf") and v > 0


def quote_currency(symbol: str) -> str:
    return symbol[3:]


def fx_source_for_symbol(symbol: str) -> tuple[str | None, str]:
    quote = quote_currency(symbol)
    if quote == "USD":
        return None, "identity"
    if quote in ("CAD", "CHF", "JPY"):
        return f"USD{quote}", "inverse"
    return f"{quote}USD", "direct"


def convert_quote_to_usd(*, symbol: str, quote_amount: float, fx_rate_value: float) -> float:
    # fx_rate_value is already quote->USD conversion factor
    return float(quote_amount) * float(fx_rate_value)


def rate_from_source(*, direction: str, source_price: float) -> float:
    if not _is_finite_positive(source_price):
        raise ValueError("invalid fx source price")
    if direction == "direct":
        return float(source_price)
    if direction == "inverse":
        return 1.0 / float(source_price)
    if direction == "identity":
        return 1.0
    raise ValueError(f"unknown fx direction: {direction}")


def resolve_fx(*, symbol: str, market: dict[str, dict[str, Any]], date: str, mode: str,
               carried_cache: dict[tuple[str, str, str], FxObservation], dates_by_symbol: dict[str, list[str]] | None = None,
               observation_ts: str | None = None) -> FxObservation:
    quote = quote_currency(symbol)
    if quote == "USD":
        return FxObservation(symbol=symbol, quote=quote, rate=1.0, source_symbol="USD", source_date=date,
                             source_price=1.0, direction="identity", carried=False, mode=mode, observation_ts=observation_ts)
    src, direction = fx_source_for_symbol(symbol)
    assert src is not None
    m = market.get(src, {})
    if mode == "mark":
        bar = m.get(date)
        if bar is not None and _is_finite_positive(bar.get("close")):
            px = float(bar["close"])
            return FxObservation(symbol, quote, rate_from_source(direction=direction, source_price=px), src, date, px, direction, False, mode, observation_ts)
    # decision mode or mark fallback: previous available close (causal for decision)
    dates = dates_by_symbol.get(src) if dates_by_symbol else m.get("_dates")
    prev_dt = None
    if dates:
        # dates are sorted
        import bisect
        if mode == "mark":
            j = bisect.bisect_right(dates, date) - 1
        else:
            j = bisect.bisect_left(dates, date) - 1
        if j >= 0:
            prev_dt = dates[j]
    if prev_dt is not None:
        bar = m.get(prev_dt)
        if bar is not None and _is_finite_positive(bar.get("close")):
            px = float(bar["close"])
            obs = FxObservation(symbol, quote, rate_from_source(direction=direction, source_price=px), src, prev_dt, px, direction, False, mode, observation_ts)
            carried_cache[(symbol, quote, mode)] = obs
            return obs
    key = (symbol, quote, mode)
    if key in carried_cache:
        prev = carried_cache[key]
        return FxObservation(symbol, quote, prev.rate, prev.source_symbol, prev.source_date, prev.source_price, prev.direction, True, mode, observation_ts)
    raise ValueError(f"No FX conversion for {symbol} on {date} mode={mode}")


def mark_position_usd(*, signed_qty: float, avg_entry_price: float, mark_price: float, multiplier: float, quote_to_usd_rate: float) -> float:
    for v, name, pos in [(signed_qty, "signed_qty", False), (avg_entry_price, "avg_entry_price", True), (mark_price, "mark_price", True), (multiplier, "multiplier", True), (quote_to_usd_rate, "quote_to_usd_rate", True)]:
        try:
            fv = float(v)
        except Exception:
            raise ValueError(f"invalid {name}")
        if fv != fv or abs(fv) == float('inf'):
            raise ValueError(f"nonfinite {name}")
        if pos and fv <= 0:
            raise ValueError(f"nonpositive {name}")
    return float(signed_qty) * (float(mark_price) - float(avg_entry_price)) * float(multiplier) * float(quote_to_usd_rate)


def liquidation_mark(*, signed_qty: float, bid: float, ask: float) -> float:
    if not _is_finite_positive(bid) or not _is_finite_positive(ask):
        raise ValueError("invalid bid/ask")
    return float(bid) if float(signed_qty) > 0 else float(ask)

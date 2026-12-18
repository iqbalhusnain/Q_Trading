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


def parse_ts_utc(value: str, *, field: str = "timestamp") -> "datetime":
    from datetime import datetime, timezone
    if value is None:
        raise ValueError(f"missing {field}")
    s = str(value).strip()
    if not s:
        raise ValueError(f"missing {field}")
    # support space separator
    if "T" not in s and " " in s:
        # only treat as datetime if it looks like a datetime (has time component)
        # keep date-only as date-only
        parts = s.split()
        if len(parts) == 2:
            s_norm = parts[0] + "T" + parts[1]
        else:
            s_norm = s
    else:
        s_norm = s
    if s_norm.endswith("Z"):
        s_norm = s_norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s_norm)
    except Exception as e:
        raise ValueError(f"invalid {field}: {value}") from e
    if dt.tzinfo is None:
        # ambiguous timezone-naive timestamp
        raise ValueError(f"ambiguous timezone-naive {field}")
    return dt.astimezone(timezone.utc)


def validate_fx_observation(*, symbol: str, fx_source: dict[str, Any] | None, quote_to_usd_rate: float | None,
                            execution_ts_utc: str | None, environment: str = "SYNTHETIC_TEST",
                            mode: str = "decision", purpose: str = "execution") -> dict[str, Any]:
    """Validate FX observation for non-USD symbols. Returns normalized info.

    purpose: execution|valuation
    mode: decision|mark
    """
    from datetime import timezone
    quote = quote_currency(symbol)
    if quote == "USD":
        # identity
        if quote_to_usd_rate is not None and abs(float(quote_to_usd_rate) - 1.0) > 1e-9:
            raise ValueError("USD identity rate must be 1.0")
        return {"status": "ok", "quote_currency": quote, "rate": 1.0, "direction": "identity"}
    if quote_to_usd_rate is None or not _is_finite_positive(quote_to_usd_rate):
        raise ValueError("missing or invalid quote_to_usd_rate")
    if fx_source is None or not isinstance(fx_source, dict):
        raise ValueError("missing fx_source")
    # required timestamp
    ts_raw = fx_source.get('source_ts') or fx_source.get('fx_source_ts') or fx_source.get('observation_ts')
    date_raw = fx_source.get('source_date')
    if ts_raw is None and date_raw is None:
        raise ValueError("missing fx observation timestamp")
    # parse execution ts
    if execution_ts_utc is None:
        raise ValueError("missing execution timestamp")
    ex_dt = parse_ts_utc(str(execution_ts_utc), field='execution_ts_utc')
    # determine observation datetime
    obs_dt = None
    obs_date = None
    if ts_raw is not None:
        obs_dt = parse_ts_utc(str(ts_raw), field='fx_source_ts')
        obs_date = obs_dt.date()
        if date_raw is not None:
            # contradictory?
            try:
                # date_raw may be date-only
                dr = str(date_raw).strip()[:10]
                if dr != obs_date.isoformat():
                    raise ValueError("contradictory fx source_date/source_ts")
            except ValueError:
                raise
    elif date_raw is not None:
        dr = str(date_raw).strip()
        # date-only observation
        try:
            from datetime import datetime
            obs_date = datetime.fromisoformat(dr[:10]).date()
        except Exception as e:
            raise ValueError("invalid fx source_date") from e
        # represent as end-of-day? No - for decision mode previous close date is enough; for timestamp comparison treat as date
        obs_dt = None
    # future observation check
    if obs_dt is not None:
        if obs_dt > ex_dt:
            raise ValueError("future FX observation")
    else:
        # date-only
        if obs_date > ex_dt.date():
            raise ValueError("future FX observation")
    # historical decision previous-close rule for non-USD
    env = str(environment).upper()
    is_historical = env in ("HISTORICAL_REPLAY",)
    if is_historical and mode == "decision":
        # strictly previous available D1 close: source date must be < execution date
        if obs_date is None or obs_date >= ex_dt.date():
            raise ValueError("historical decision FX must use strictly previous D1 close")
    # mark mode: same-day allowed only for mark/EOD purpose (not decision)
    if mode == "mark" and purpose == "decision":
        # shouldn't happen
        pass
    return {"status": "ok", "quote_currency": quote, "rate": float(quote_to_usd_rate), "obs_dt": obs_dt.isoformat() if obs_dt else None, "obs_date": obs_date.isoformat() if obs_date else None}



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

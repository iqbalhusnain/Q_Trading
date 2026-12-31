"""Read-only terminal boundary. Bind only required data operations."""
import math
import time
from datetime import datetime, timezone


class Adapter:
    __slots__ = ("_init", "_stop", "_info", "_names", "_symbol", "_tick", "_rates", "_daily",
                 "_history", "_all_ticks")

    def __init__(self, api=None):
        if api is None:
            import MetaTrader5 as api
        self._init = api.initialize
        self._stop = api.shutdown
        self._info = api.terminal_info
        self._names = api.symbols_get
        self._symbol = api.symbol_info
        self._tick = api.symbol_info_tick
        self._rates = api.copy_rates_from_pos
        self._daily = api.TIMEFRAME_D1
        try:
            self._history = api.copy_ticks_range
            self._all_ticks = api.COPY_TICKS_ALL
        except AttributeError:
            self._history = None

    def journal(self):
        from pathlib import Path
        info=self._info()
        if not info or not info.connected:
            raise ConnectionError
        return Path(info.data_path)/"logs",info.company

    def ticks(self,name,start,end):
        """Bounded UTC read. The provider includes the final timestamp."""
        if self._history is None or not 0 < end-start <= 86400 or end > time.time():
            raise ConnectionError
        rows=self._history(name,datetime.fromtimestamp(start,timezone.utc),
                           datetime.fromtimestamp(end,timezone.utc),self._all_ticks)
        if rows is None:
            raise ConnectionError
        return rows[rows["time_msc"]<end*1000]

    def connect(self, path=None):
        for _ in range(2):
            try:
                if self._init(*([path] if path else []), timeout=15000):
                    info = self._info()
                    if info and info.connected:
                        return True
            except Exception:
                pass  # provider errors can include private terminal details
            self.close()
        return False

    def close(self):
        self._stop()

    def symbols(self):
        rows = self._names()
        if rows is None:
            raise ConnectionError
        return {s.name for s in rows}

    def specification(self, name):
        s = self._symbol(name)
        if s is None:
            raise ConnectionError
        return dict(base=s.currency_base, quote=s.currency_profit, digits=s.digits, point=s.point,
                    tick_size=s.trade_tick_size, contract=s.trade_contract_size, minimum=s.volume_min,
                    maximum=s.volume_max, step=s.volume_step, visible=s.visible)

    def sample(self, name, age, now=None, closed=False):
        start = time.time() if now is None else now
        tick = self._tick(name)
        end = time.time() if now is None else now
        data = dict(request_utc=start, ingestion_utc=end, latency_ms=(end-start)*1000)
        if tick is None:
            return data, "MISSING_TICK"
        ts = tick.time_msc / 1000
        valid = math.isfinite(tick.bid) and math.isfinite(tick.ask) and 0 < tick.bid <= tick.ask
        data.update(source_utc=ts, offset_ms=(ts-end)*1000, age_seconds=end-ts, valid=valid)
        if not valid or not math.isfinite(ts) or ts <= 0:
            return data, "INVALID_QUOTE"
        data.update(bid=tick.bid, ask=tick.ask, spread=tick.ask-tick.bid)
        if ts > end:
            return data, "FUTURE_QUOTE"
        if end-ts > age:
            return data, "MARKET_CLOSED" if closed or (now is None and weekend(end)) else "STALE_QUOTE"
        return data, "READY"

    def quote(self, name, now, age, closed=False):
        data, reason = self.sample(name, age, now, closed)
        data["initial_reason"] = reason
        if reason == "FUTURE_QUOTE" and now is None and data["offset_ms"] <= 3000:
            time.sleep(data["offset_ms"] / 1000)
            checked = time.time()
            data.update(checked_utc=checked, age_seconds=checked-data["source_utc"])
            if 0 <= data["age_seconds"] <= age:
                reason = "READY"
        if reason in ("FUTURE_QUOTE", "MISSING_TICK"):
            reason = "INVALID_QUOTE" if reason == "FUTURE_QUOTE" else "STALE_QUOTE"
        return data, reason

    def minutes(self, name, count):
        """Read only MT5 TIMEFRAME_M1 (one minute) for D1 corroboration."""
        rows = self._rates(name, 1, 0, count)
        if rows is None:
            raise ConnectionError
        return rows

    def daily(self, name, count):
        rows = self._rates(name, self._daily, 0, count)
        if rows is None:
            raise ConnectionError
        return rows


def mapping(symbol, names, configured):
    if symbol in names:
        return symbol
    if symbol in configured:
        choices = {configured[symbol]} & names
    else:
        choices = {n for n in names if n.startswith(symbol) or n.endswith(symbol)}
    if len(choices) != 1:
        raise ValueError("AMBIGUOUS_SYMBOL" if choices else "MISSING_SYMBOL")
    return choices.pop()


def compatible(symbol, spec):
    expected = {"XAUUSD":100, "XAGUSD":5000}.get(symbol, 100000)
    precision = 3 if symbol.endswith("JPY") or symbol.startswith(("XAU","XAG")) else 5
    return (spec["contract"] == expected and spec["digits"] == precision
            and (spec["tick_size"] == spec["point"] or
                 (symbol == "XAUUSD" and spec["tick_size"] == 10*spec["point"]))
            and spec["base"] == symbol[:3] and spec["quote"] == symbol[3:]
            and all(math.isfinite(spec[k]) and spec[k] > 0
                    for k in ("point", "tick_size", "contract", "minimum", "maximum", "step"))
            and 0 <= spec["digits"] <= 12 and spec["minimum"] <= spec["maximum"]
            and spec["step"] <= spec["minimum"]
            and all(math.isclose(spec[k]/spec["step"], round(spec[k]/spec["step"]), abs_tol=1e-8)
                    for k in ("minimum","maximum"))
            and math.isclose(spec["point"], 10 ** -spec["digits"]))


def weekend(now):
    t = datetime.fromtimestamp(now, timezone.utc)
    return t.weekday() == 5 or (t.weekday() == 6 and t.hour < 20)

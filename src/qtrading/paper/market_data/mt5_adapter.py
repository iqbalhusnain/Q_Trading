"""Read-only terminal boundary. Bind only required data operations."""
import math
import time
from datetime import datetime, timezone


class Adapter:
    __slots__ = ("_init", "_stop", "_info", "_names", "_symbol", "_tick", "_rates", "_daily")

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

    def quote(self, name, now, age, closed=False):
        tick = self._tick(name)
        if now is None:
            now = time.time()
            closed = weekend(now)
        if tick is None:
            return {}, "MARKET_CLOSED" if closed else "STALE_QUOTE"
        ts = tick.time_msc / 1000
        data = dict(bid=tick.bid, ask=tick.ask, spread=tick.ask-tick.bid, source_utc=ts, ingestion_utc=now)
        if not all(math.isfinite(x) for x in data.values()) or not 0 < tick.bid <= tick.ask or ts > now:
            return {}, "INVALID_QUOTE"
        if now-ts > age:
            return data, "MARKET_CLOSED" if closed else "STALE_QUOTE"
        return data, "READY"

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
    return (spec["base"] == symbol[:3] and spec["quote"] == symbol[3:]
            and all(math.isfinite(spec[k]) and spec[k] > 0
                    for k in ("point", "tick_size", "contract", "minimum", "maximum", "step"))
            and 0 <= spec["digits"] <= 12 and spec["minimum"] <= spec["maximum"]
            and spec["step"] <= spec["maximum"]
            and math.isclose(spec["point"], 10 ** -spec["digits"]))


def weekend(now):
    t = datetime.fromtimestamp(now, timezone.utc)
    return t.weekday() == 5 or (t.weekday() == 6 and t.hour < 20)

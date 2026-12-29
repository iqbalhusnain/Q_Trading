"""Acquire one independent private initialization candidate without touching prior versions."""
import time
from mt5_diagnostics import Adapter, POINTS, Path, closing, sys, open_cache
from qtrading.paper.market_data.mt5_adapter import mapping, compatible
from qtrading.paper.market_data.market_cache import refresh


def acquire(path, terminal):
    path.touch(exist_ok=False)
    with closing(Adapter()) as api, closing(open_cache(path)) as cache:
        if not api.connect(terminal):
            raise ConnectionError
        names = api.symbols()
        for symbol in POINTS:
            name = mapping(symbol, names, {})
            spec = api.specification(name)
            if not compatible(symbol, spec):
                raise ValueError(symbol)
            refresh(cache, api, symbol+"|"+name, name, spec["point"], time.time(), True)


if __name__ == "__main__":
    acquire(Path(sys.argv[1]),sys.argv[2])

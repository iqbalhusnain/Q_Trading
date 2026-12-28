"""Causal, stateless diagnostics. Never advance a trading account."""
import time
import numpy as np
from ..strategy_c import StrategyCInstrument
from ..indicators import efficiency_ratio_at, vol_at, zscore_at, cross_sign, PCTL_MIN, ER_WIN
from .market_cache import date, gaps, load, refresh
from .mt5_adapter import compatible, mapping, weekend


def indicators(values):
    prices = np.asarray(values, dtype=float)
    engine = StrategyCInstrument("diagnostic")
    signals = {}
    for i in range(len(prices)):
        engine.er.append(efficiency_ratio_at(prices, i))
        engine.vol.append(vol_at(prices, i))
        sign = cross_sign(zscore_at(prices, i-1), zscore_at(prices, i))
        if sign and engine._regime_at(i) == (2, 2):
            signals[i] = sign
    i = len(prices)-1
    er, vol = engine._regime_at(i)
    z = zscore_at(prices, i)
    ready = len(prices) >= ER_WIN + PCTL_MIN and er >= 0 and vol >= 0 and np.isfinite(z)
    return dict(z=float(z), er=engine.er[i], volatility=engine.vol[i], er_class=er,
                vol_class=vol, signal=signals.get(i, 0), warm=bool(ready)), signals


def overlap(path, bars, point, signals):
    import pandas as pd
    from tp_svr_replication import causal_spread
    frame = pd.read_csv(path)
    local = pd.to_datetime(frame.datetime).dt.date.tolist()
    values = frame[["open","high","low","close"]].to_numpy(float)
    spread = causal_spread(frame.spread.to_numpy(float)*point)
    remote = [date(t) for t in bars]
    left, right = max(local[0], remote[0]), min(local[-1], remote[-1])
    a = {d:i for i,d in enumerate(local) if left <= d <= right}
    b = {d:i for i,d in enumerate(remote) if left <= d <= right}
    common = sorted(a.keys() & b.keys())
    result = dict(aligned=len(common), local_only=len(a.keys()-b.keys()), broker_only=len(b.keys()-a.keys()))
    if common:
        _, original = indicators(values[:,3])
        _, aligned = indicators(values[a[common[0]]:,3])
        prices = np.column_stack((values, spread))
        received = np.array(list(bars.values()))
        delta = np.abs([prices[a[d]]-received[b[d]] for d in common])
        for k,v in zip(("open","high","low","close","spread"), delta.max(axis=0)):
            result["max_abs_"+k] = float(v)
        result["matched_start_signal_differences"] = sum(
            aligned.get(a[d]-a[common[0]]) != signals.get(b[d]) for d in common)
        result["signal_differences"] = sum(original.get(a[d]) != signals.get(b[d]) for d in common)
    return result


def require_fx(rows):
    usable = {r["symbol"] for r in rows if r["status"] == "READY"}
    for r in rows:
        q = r["symbol"][3:]
        if r["status"] == "READY" and q != "USD" and not usable.intersection((q+"USD","USD"+q)):
            r["status"] = "MISSING_FX"


def inspect(api, points, lots, config, now, age, cache=None, sync=False, local=None, audit=False):
    names = api.symbols()
    rows = []
    for symbol, point in points.items():
        row = dict(symbol=symbol, status="MISSING_SYMBOL")
        rows.append(row)
        try:
            name = row["broker"] = mapping(symbol, names, config)
            spec = api.specification(name)
            row.update(spec)
            row["contract_difference"] = spec["contract"] - lots.get(symbol, 100000)
            if not compatible(symbol, spec):
                row["status"] = "INCOMPATIBLE_SYMBOL"
                continue
            tick, status = api.quote(name, now, age, weekend(now) if now is not None else False)
            row.update(tick, status=status)
            if cache is None:
                continue
            key = symbol + "|" + name
            observed = time.time() if now is None else now
            try:
                bars = (refresh(cache, api, key, name, spec["point"], observed, audit)
                        if sync else load(cache, key))
            except ValueError as exc:
                if str(exc) != "REVISED_BAR":
                    raise
                bars = load(cache, key)
            row["revisions"] = cache.execute(
                "SELECT count(*) FROM revisions WHERE symbol=?", (key,)).fetchone()[0]
            if not bars:
                raise ValueError("INSUFFICIENT_HISTORY")
            row.update(completed=len(bars), last=str(date(max(bars))), missing_weekdays=len(gaps(bars)))
            metrics, signals = indicators([v[3] for v in bars.values()])
            row.update(metrics)
            if row["revisions"]:
                row["status"] = "REVISED_BAR"
                row["warm"] = False
            elif not metrics["warm"]:
                row["status"] = "INSUFFICIENT_HISTORY"
            elif observed-max(bars) > 5*86400:
                row["status"] = "MISSING_SESSION"
            if local:
                row.update(overlap(local / (symbol+"_D1.csv"), bars, point, signals))
        except ValueError as exc:
            row["status"] = str(exc) if str(exc) in {
                "MISSING_SYMBOL","AMBIGUOUS_SYMBOL","INVALID_BAR","MISSING_SESSION",
                "INSUFFICIENT_HISTORY","REVISED_BAR"} else "INVALID_BAR"
        except ConnectionError:
            row["status"] = "TERMINAL_DISCONNECTED"
    require_fx(rows)
    return rows

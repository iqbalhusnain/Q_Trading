"""Causal, stateless diagnostics. Never advance a trading account."""
import time
import numpy as np
from ..strategy_c import StrategyCInstrument
from ..indicators import efficiency_ratio_at, vol_at, zscore_at, cross_sign, PCTL_MIN, ER_WIN
from .market_cache import date, gaps, load, refresh, last_check
from .readiness import conversion, decision, feed_session_check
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
    sources = {r["symbol"]:r for r in rows}
    for r in rows:
        r.update(conversion(r, sources))
        if r["status"] == "READY" and (r["decision_fx"] != "OK" or r["mark_fx"] != "OK"):
            r["status"] = "MISSING_FX"
    for r in rows:
        r.pop("_close", None)
        r.pop("_rate", None)


def inspect(api, points, lots, config, now, age, cache=None, sync=False, local=None, audit=False, watch=None,
            verified_feed=False):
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
            row["compatible"] = True
            tick, status = api.quote(name, now, age, weekend(now) if now is not None else False)
            row.update(tick, status=status, quote_status=status)
            if cache is None:
                continue
            key = symbol + "|" + name
            observed = time.time() if now is None else now
            if watch is not None:
                watch.check(key,name,spec["point"],observed)
                row["reconnect_check"]="CHECKED"
            try:
                bars = (refresh(cache, api, key, name, spec["point"], observed, audit)
                        if sync else load(cache, key))
            except ValueError as exc:
                if str(exc) != "REVISED_BAR":
                    raise
                bars = load(cache, key)
            if sync and now is None:
                latest = cache.execute("SELECT opening FROM sessions WHERE symbol=?", (key,)).fetchone()
                if latest and time.time()-latest[0] >= 86400:
                    # Terminal startup may return yesterday's cached snapshot.
                    time.sleep(0.25)
                    observed = time.time()
                    try:
                        bars = refresh(cache, api, key, name, spec["point"], observed)
                    except ValueError as exc:
                        if str(exc) != "REVISED_BAR":
                            raise
            check=last_check(cache,key)
            if check and check[0]=="PENDING_VALIDATION":
                raise ValueError("PENDING_VALIDATION")
            row["revisions"] = cache.execute(
                "SELECT count(*) FROM revisions WHERE symbol=?", (key,)).fetchone()[0]
            if not bars:
                raise ValueError("INSUFFICIENT_HISTORY")
            row.update(completed=len(bars), last=str(date(max(bars))), missing_weekdays=len(gaps(bars)))
            metrics, signals = indicators([v[3] for v in bars.values()])
            row.update(metrics)
            witness = cache.execute("SELECT opening FROM sessions WHERE symbol=?", (key,)).fetchone()
            opening = witness[0] if witness else 0
            if status=="READY" and tick["source_utc"]<opening:
                row.update(status="STALE_QUOTE",quote_status="PRE_SESSION_QUOTE")
            row.update(opening_ts=opening, opening=str(date(opening)), _close=bars[max(bars)][3],
                       session_check=feed_session_check(bars,opening,observed,symbol,verified_feed),
                       revision=decision(cache,key,bars))
            row["approval_status"] = row["revision"]
            if row["revisions"]:
                row["revision"] = "DISPUTED"
            row["revision_block"] = bool(row["revisions"] or row["revision"] == "REVIEW_REQUIRED")
            if row["revision_block"]:
                row["status"] = "REVISED_BAR"
            elif not metrics["warm"]:
                row["status"] = "INSUFFICIENT_HISTORY"
            elif row["session_check"] != "COMPLETE":
                row["status"] = "MISSING_SESSION"
            if local:
                row.update(overlap(local / (symbol+"_D1.csv"), bars, point, signals))
        except ValueError as exc:
            row["status"] = str(exc) if str(exc) in {
                "MISSING_SYMBOL","AMBIGUOUS_SYMBOL","INVALID_BAR","MISSING_SESSION",
                "INSUFFICIENT_HISTORY","REVISED_BAR","PENDING_VALIDATION",
                "RECONNECT_CONFLICT","RECONNECT_INCOMPLETE"} else "INVALID_BAR"
            if watch is not None:
                row.update(reconnect_check=row["status"],revision_block=True)
        except ConnectionError:
            row["status"] = "TERMINAL_DISCONNECTED"
    if cache is not None:
        require_fx(rows)
    return rows

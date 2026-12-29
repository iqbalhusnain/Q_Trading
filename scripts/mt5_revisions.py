"""Compare two private downloads with retained disputed observations."""
import argparse
import csv
import json
import sqlite3
from mt5_diagnostics import Path, closing, open_cache, ROOT, POINTS
from qtrading.paper.market_data.market_cache import load, date
from qtrading.paper.market_data.readiness import record, digest
from qtrading.paper.market_data.audit import indicators

OUT = ROOT/"results/paper_trading_3d1"


def write(name, rows):
    OUT.mkdir(exist_ok=True, parents=True)
    with (OUT/name).open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def regime(prices,path):
    from qtrading.paper.strategy_c import StrategyCInstrument
    from qtrading.paper.indicators import efficiency_ratio_at, vol_at
    import numpy as np
    engine = StrategyCInstrument("audit")
    values = np.array(prices)
    engine.er = [efficiency_ratio_at(values,i) for i in range(len(values))]
    engine.vol = [vol_at(values,i) for i in range(len(values))]
    return [engine._regime_at(i-1) for i in path]


def compare(old, candidate, repeat, symbols=POINTS):
    results = []
    for sym in symbols:
        key = sym+"|"+sym
        first, second = load(candidate,key), load(repeat,key)
        original = load(old,key)
        if not first or first != second:
            raise ValueError(sym+" unstable downloads")
        changes = [t for t in original if t in first and original[t] != first[t]]
        if not changes:
            continue
        record(candidate,key,first,"Material change from retained initialization history")
        for t in changes:
            prior = old.execute("SELECT new FROM revisions WHERE symbol=? AND stamp=?", (key,t)).fetchall()
            before = dict(first)
            before[t] = original[t]
            result = dict(symbol=sym, date=str(date(t)), stable=first==second,
                          matches_recorded_revision=any(json.loads(v)==first[t] for v, in prior),
                          subsequent=sum(i>t for i in first), subsequent_changes=sum(
                              i>t and first[i]!=second[i] for i in first))
            for k,v,new in zip(("open","high","low","close","spread"),original[t],first[t]):
                result["delta_"+k] = new-v
            x = [v[3] for v in before.values()]
            y = [v[3] for v in first.values()]
            # Recompute the full regime path once per version.
            a,sa = indicators(x)
            b,sb = indicators(y)
            path = range(list(first).index(t)+1, len(x)+1)
            result["regime_changes"] = sum(a!=b for a,b in zip(regime(x,path),regime(y,path)))
            result["crossing_changes"] = sum(sa.get(i)!=sb.get(i) for i in range(len(y)))
            for k in ("z","er","volatility"):
                result["latest_delta_"+k] = b[k]-a[k]
            result["latest_regime_changed"] = any(a[k]!=b[k] for k in ("er_class","vol_class"))
            results.append(result)
            print(sym, result, digest(first), flush=True)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prior-working",type=Path)
    parser.add_argument("original",type=Path)
    parser.add_argument("candidate",type=Path)
    parser.add_argument("repeat",type=Path)
    args = parser.parse_args()
    if len({p.resolve() for p in vars(args).values() if p}) != 3+bool(args.prior_working):
        parser.error("three distinct databases required")
    with closing(sqlite3.connect(args.original.resolve().as_uri()+"?mode=ro",uri=True)) as old, closing(
            open_cache(args.candidate)) as candidate, closing(sqlite3.connect(
                args.repeat.resolve().as_uri()+"?mode=ro",uri=True)) as repeat:
        results = compare(old,candidate,repeat)
        if args.prior_working:
            with closing(sqlite3.connect(args.prior_working.resolve().as_uri()+"?mode=ro",uri=True)) as prior:
                results.extend(compare(prior,candidate,repeat,["CADJPY"]))
        write("revision_reconciliation.csv",results)

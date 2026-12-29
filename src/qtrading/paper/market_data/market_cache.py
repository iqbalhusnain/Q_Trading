"""Private D1 journal. A later broker opening proves completion."""
from datetime import datetime, timezone, timedelta
import json
import math
import sqlite3

from ..indicators import ER_WIN, PCTL_WINDOW

WINDOW = ER_WIN + PCTL_WINDOW


def date(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date()


def gaps(bars):
    dates = sorted(date(t) for t in bars)
    return [str(a + timedelta(days=i)) for a, b in zip(dates, dates[1:])
            for i in range(1, (b-a).days) if (a.weekday()+i) % 7 < 5]


def open_cache(path):
    c = sqlite3.connect(path)
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if names - {"completed_d1", "revisions", "sessions", "decisions"}:
        c.close()
        raise ValueError("Dedicated market cache required")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=FULL")
    c.execute("CREATE TABLE IF NOT EXISTS completed_d1(symbol TEXT, stamp INTEGER, payload TEXT, "
              "ingested REAL, PRIMARY KEY(symbol,stamp))")
    c.execute("CREATE TABLE IF NOT EXISTS revisions(symbol TEXT, stamp INTEGER, old TEXT, new TEXT, "
              "observed REAL, PRIMARY KEY(symbol,stamp,new))")
    c.execute("CREATE TABLE IF NOT EXISTS sessions(symbol TEXT PRIMARY KEY, opening INTEGER, observed REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS decisions(symbol TEXT, version INTEGER, digest TEXT, "
              "reason TEXT, decided REAL, PRIMARY KEY(symbol,version))")
    return c


def load(c, key):
    return {t: json.loads(v) for t,v in c.execute(
        "SELECT stamp,payload FROM completed_d1 WHERE symbol=? ORDER BY stamp", (key,))}


def refresh(c, api, key, broker, point, now, audit=False):
    previous = load(c, key)
    count = WINDOW + 1
    if previous and not audit:
        count = max(10, int((now-max(previous))/86400)+8)
    rows = api.daily(broker, count)
    if len(rows) < 2:
        raise ValueError("INSUFFICIENT_HISTORY")
    stamps = [int(r["time"]) for r in rows]
    if stamps != sorted(set(stamps)) or stamps[-1] > now or stamps[0] <= 0:
        raise ValueError("INVALID_BAR")
    if previous and max(previous) not in stamps[:-1]:
        raise ValueError("MISSING_SESSION")
    incoming = {}
    for r,t in zip(rows, stamps[:-1]):
        o,h,l,x,spread = [float(r[k]) for k in ("open","high","low","close","spread")]
        if not (all(map(math.isfinite, (o,h,l,x,spread))) and 0 < l <= min(o,x)
                and max(o,x) <= h and spread >= 0):
            raise ValueError("INVALID_BAR")
        incoming[t] = [o,h,l,x,spread*point]
    if any(t >= stamps[0] and t not in incoming for t in previous):
        raise ValueError("MISSING_SESSION")
    changes = [(key,t,json.dumps(previous[t]),json.dumps(v),now)
               for t,v in incoming.items() if t in previous and previous[t] != v]
    with c:
        if changes:
            c.executemany("INSERT OR IGNORE INTO revisions VALUES (?,?,?,?,?)", changes)
        else:
            c.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)", (key,stamps[-1],now))
            c.executemany("INSERT OR IGNORE INTO completed_d1 VALUES (?,?,?,?)",
                          [(key,t,json.dumps(v),now) for t,v in incoming.items()])
    if changes:
        raise ValueError("REVISED_BAR")
    return load(c, key)

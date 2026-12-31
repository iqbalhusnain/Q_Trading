"""Private D1 observations with successor, repeat-window and M1 checks."""
from datetime import datetime, timezone, timedelta
import json
import math
import sqlite3
import time
import hashlib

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
    if names - {"completed_d1", "revisions", "sessions", "decisions", "candle_checks",
                "feed_events","feed_scans","feed_cursor","feed_conflicts"}:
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
    c.execute("""CREATE TABLE IF NOT EXISTS candle_checks(
        id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, stamp INTEGER NOT NULL,
        successor INTEGER NOT NULL, state TEXT NOT NULL, observed REAL NOT NULL,
        recorded REAL NOT NULL, payload TEXT NOT NULL, reason TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS checks_by_symbol ON candle_checks(symbol,id)")
    return c


def load(c, key):
    return {t: json.loads(v) for t,v in c.execute(
        "SELECT stamp,payload FROM completed_d1 WHERE symbol=? ORDER BY stamp", (key,))}


def _price(row, point):
    o,h,l,x,spread = (float(row[k]) for k in ("open","high","low","close","spread"))
    if not (all(math.isfinite(v) for v in (o,h,l,x,spread,spread*point))
            and 0 < l <= min(o,x) <= max(o,x) <= h and spread >= 0):
        raise ValueError("INVALID_BAR")
    return [o,h,l,x,spread*point]


def _daily(rows, point, now):
    if len(rows)<2:
        raise ValueError("INSUFFICIENT_HISTORY")
    stamps=[int(r["time"]) for r in rows]
    if stamps!=sorted(set(stamps)) or stamps[-1]>now or stamps[0]<=0:
        raise ValueError("INVALID_BAR")
    witness=float(rows[-1]["open"])
    if not 0<witness<math.inf:
        raise ValueError("INVALID_BAR")
    volumes={t:int(r["tick_volume"]) for t,r in zip(stamps,rows[:-1])}
    if min(volumes.values())<=0:
        raise ValueError("INVALID_BAR")
    return {t:_price(r,point) for t,r in zip(stamps,rows[:-1])},stamps[-1],witness,volumes


def _minutes(source, broker, start, successor, now, point):
    # Use observed session endpoints, including weekends and DST shifts.
    count=min(50000, int((now-start)//60)+4)
    rows=source.minutes(broker,count)
    times=[int(r["time"]) for r in rows]
    if not times or times!=sorted(set(times)) or times[-1]>now or times[-1]<successor:
        return {}
    return {t:[*_price(r,point),int(r["tick_volume"])] for t,r in zip(times,rows) if start<=t<successor}


def _aggregate(minutes,start,end):
    part=[q for t,q in minutes.items() if start<=t<end]
    if not part or any(q[5]<=0 for q in part):
        return None
    return [part[0][0],max(q[1] for q in part),min(q[2] for q in part),
            part[-1][3],min(q[4] for q in part),sum(q[5] for q in part)]


def last_check(c,key):
    return c.execute("SELECT state,stamp,successor FROM candle_checks WHERE symbol=? ORDER BY id DESC LIMIT 1",
                     (key,)).fetchone()


def refresh(c, api, key, broker, point, now, audit=False):
    """No accepted write until two D1 views and the M1 rollup agree."""
    if not math.isfinite(point) or point<=0 or ("|" in key and key.split("|",1)[1]!=broker):
        raise ValueError("INVALID_BAR")
    previous=load(c,key)
    count=WINDOW+1 if audit or not previous else max(10,int((now-max(previous))/86400)+8)
    incoming,successor,witness,volumes=_daily(api.daily(broker,count),point,now)
    latest=max(incoming)
    prior=c.execute("SELECT opening FROM sessions WHERE symbol=?",(key,)).fetchone()
    if previous and (max(previous) not in incoming or any(
            t>=min(incoming) and t not in incoming for t in previous)):
        raise ValueError("MISSING_SESSION")
    if prior and (successor<prior[0] or (successor>prior[0] and prior[0] not in incoming)):
        raise ValueError("MISSING_SESSION")

    def log(state,stamp,reason,body,end=successor):
        payload=json.dumps(dict(broker=broker,point=point,witness=witness,**body),
                           allow_nan=False,sort_keys=True)
        last=c.execute("SELECT stamp,successor,state,payload,reason FROM candle_checks "
                       "WHERE symbol=? ORDER BY id DESC LIMIT 1",(key,)).fetchone()
        if last and tuple(last)==(stamp,end,state,payload,reason):
            return
        c.execute("""INSERT INTO candle_checks
            (symbol,stamp,successor,state,observed,recorded,payload,reason)
            VALUES(?,?,?,?,?,?,?,?)""",(key,stamp,end,state,now,time.time(),payload,reason))

    # The immutable five-field strategy series has no volume column.
    # Reuse the original D1/M1 witness for each validated bar, including
    # earlier members of a catch-up batch. Never infer legacy volumes.
    accepted_volumes={}
    for (payload,) in c.execute(
            "SELECT payload FROM candle_checks WHERE symbol=? AND state='FINALIZED' "
            "AND stamp>=? ORDER BY id", (key,min(incoming))):
        for stamp,values in json.loads(payload)["candidate"].items():
            accepted_volumes.setdefault(int(stamp),values[5])

    def disputes(view,counts,end,source_open):
        found=False
        with c:
            for t,q in view.items():
                if t not in previous:
                    continue
                old=previous[t]
                if t in accepted_volumes and accepted_volumes[t]!=counts[t]:
                    old=old+[accepted_volumes[t]]
                    q=q+[counts[t]]
                if old!=q:
                    found=True
                    c.execute("INSERT OR IGNORE INTO revisions VALUES(?,?,?,?,?)",
                              (key,t,json.dumps(old),json.dumps(q),now))
                    log("DISPUTED",t,"accepted conflict",dict(original=old,candidate=q,source_open=source_open),end)
        if found:
            raise ValueError("REVISED_BAR")

    disputes(incoming,volumes,successor,witness)
    current=last_check(c,key)
    new=sorted(incoming.keys()-previous.keys())
    verified=not new and current and tuple(current)==("FINALIZED",latest,successor)
    if verified and not audit:
        return previous

    # On bootstrap the older D1 history is compared across both windows.
    # On catch-up every newly closed session needs its own intraday evidence.
    targets=new if previous and new else [latest]
    body=dict(candidate={t:[*incoming[t],volumes[t]] for t in targets},
              view_sha256=hashlib.sha256(json.dumps(incoming).encode()).hexdigest())
    if not verified:
        with c:
            log("PENDING_VALIDATION",latest,"successor observed",body)
    minutes=_minutes(api,broker,targets[0],successor,now,point)
    second,end,opening,repeat_volumes=_daily(api.daily(broker,count+3),point,now)
    disputes(second,repeat_volumes,end,opening)
    body.update(repeat={t:[*second[t],repeat_volumes[t]] if t in second else None for t in targets},repeat_end=end,repeat_open=opening,
                minute_count=len(minutes),minute_last=max(minutes,default=None),
                minute_sha256=hashlib.sha256(json.dumps(minutes).encode()).hexdigest())
    bounds=[*targets[1:],successor]
    rollups={t:_aggregate(minutes,t,e) for t,e in zip(targets,bounds)}
    body["rollups"]=rollups
    reason=None
    if ((successor,witness)!=(end,opening) or body["candidate"]!=body["repeat"]
            or incoming!={t:q for t,q in second.items() if t>=min(incoming)}):
        reason="D1 snapshots disagree"
    elif body["candidate"]!=rollups:
        reason="M1 rollup unavailable or inconsistent"
    if reason:
        with c:
            log("PENDING_VALIDATION",latest,reason,body)
        raise ValueError("PENDING_VALIDATION")
    if verified:
        return previous
    with c:
        c.execute("BEGIN IMMEDIATE")
        if load(c,key)!=previous:
            raise ValueError("CONCURRENT_REFRESH")
        c.executemany("INSERT INTO completed_d1 VALUES (?,?,?,?)",
                      [(key,t,json.dumps(incoming[t]),now) for t in new])
        c.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?)",(key,successor,now))
        log("FINALIZED",latest,"matched",body)
    return load(c,key)

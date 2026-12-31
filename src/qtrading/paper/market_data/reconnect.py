"""Persistent, read-only upstream validation. Never revises an accepted candle."""
from datetime import datetime, timedelta
import hashlib
import io
import os
import re
import zlib

import numpy as np

from .corroboration import incidents, minute_check
from .market_cache import _daily, _aggregate, _price


def sleep_counter():
    """Windows elapsed including sleep minus unbiased awake time, in seconds."""
    if os.name!="nt":
        return None
    import ctypes
    kernel=ctypes.windll.kernel32
    value=ctypes.c_ulonglong()
    kernel.GetTickCount64.restype=ctypes.c_ulonglong
    if kernel.QueryUnbiasedInterruptTime(ctypes.byref(value)):
        return kernel.GetTickCount64()/1000-value.value/10000000
    return None


def schema(c):
    with c:
        c.execute("""CREATE TABLE IF NOT EXISTS feed_events(
            stamp REAL, kind TEXT, since INTEGER, PRIMARY KEY(stamp,kind))""")
        c.execute("""CREATE TABLE IF NOT EXISTS feed_cursor(
            symbol TEXT PRIMARY KEY, event REAL, start INTEGER, through INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS feed_scans(
            symbol TEXT, start INTEGER, through INTEGER, sha TEXT, observed REAL,
            evidence BLOB, PRIMARY KEY(symbol,start,through,sha))""")
        c.execute("""CREATE TABLE IF NOT EXISTS feed_conflicts(
            symbol TEXT, stamp INTEGER, reason TEXT, sha TEXT, observed REAL,
            PRIMARY KEY(symbol,stamp,reason,sha))""")
        for table in ("feed_scans","feed_events","feed_conflicts"):
            for operation in ("UPDATE","DELETE"):
                c.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation}
                  BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'immutable evidence'); END""")


def held(c,key):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='feed_conflicts'").fetchone()
                and c.execute("SELECT 1 FROM feed_conflicts WHERE symbol=?",(key,)).fetchone())


def save(c,key,start,end,now,daily,minutes,ticks,issues):
    # Persist only the time interval examined. Identical data is idempotent.
    out=io.BytesIO()
    np.savez(out,daily=daily,minutes=minutes,ticks=ticks)
    data=out.getvalue()
    sha=hashlib.sha256(data).hexdigest()
    with c:
        c.execute("INSERT OR IGNORE INTO feed_scans VALUES(?,?,?,?,?,?)",
                  (key,start,end,sha,now,zlib.compress(data)))
        for stamp,reason in issues:
            c.execute("INSERT OR IGNORE INTO feed_conflicts VALUES(?,?,?,?,?)",
                      (key,stamp,reason,sha,now))


def flagged_minutes(ticks,point):
    """Reconstruct the observed bid-bar convention, preserving all raw ticks.

    While bid volume is one, the platform updates the initial spread on
    ask-only updates. Starting at the second bid it keeps the running minimum.
    OHLC is always tested independently. Unsupported grids fail closed.
    """
    stamps=ticks["time_msc"]//60000*60
    times,index,counts=np.unique(stamps,return_index=True,return_counts=True)
    bid=(ticks["flags"] & 2)!=0
    price=ticks["bid"]
    ask=ticks["ask"]
    scale=round(1/point)
    if (scale<=0 or 1/scale!=point or not bid[index].all() or
            np.any(ask<price) or np.any(price<=0) or
            np.any((np.diff(price)!=0)&~bid[1:])):
        raise ValueError("RECONNECT_INCOMPLETE")
    for side in (price,ask):
        if (not np.isfinite(side).all() or
                np.any(np.abs(side-np.rint(side*scale)/scale)>np.spacing(side))):
            raise ValueError("RECONNECT_INCOMPLETE")
    spreads=np.rint(ask*scale)-np.rint(price*scale)
    cumulative=np.cumsum(bid)
    volume=cumulative-np.repeat(cumulative[index]-1,counts)
    # Keep the final version of the first bid's initial spread and every
    # subsequent spread, even when the quote only updated the ask.
    retain=(volume!=1)|np.r_[bid[1:]|(stamps[1:]!=stamps[:-1]),True]
    return times,dict(open=price[index],close=price[index+counts-1],
                      high=np.maximum.reduceat(price,index),low=np.minimum.reduceat(price,index),
                      spread=np.minimum.reduceat(np.where(retain,spreads,np.inf),index),
                      tick_volume=np.add.reduceat(bid.astype(int),index))


def compare(start,end,minutes,ticks,point):
    """Return proven disagreements separately from incomplete evidence."""
    if (np.any(np.diff(minutes["time"])<=0) or np.any(minutes["time"]%60) or
            np.any(np.diff(ticks["time_msc"])<0)):
        raise ValueError("RECONNECT_INCOMPLETE")
    issues=[]
    gaps=False
    if len(ticks) and "flags" in ticks.dtype.names:
        times,values=flagged_minutes(ticks,point)
        common,a,b=np.intersect1d(times,minutes["time"],return_indices=True)
        gaps=len(common)!=len(times) or len(common)!=len(minutes)
        for key,data in values.items():
            for t in common[data[a]!=minutes[key][b]]:
                issues.append((int(t),key.upper()))
        return issues,gaps
    by_time={int(v["time"]):v for v in minutes}
    bounds=np.searchsorted(ticks["time_msc"],np.arange(start,end+60,60)*1000)
    for offset,t in enumerate(range(start,end,60)):
        group=ticks[bounds[offset]:bounds[offset+1]]
        row=by_time.get(t)
        if row is None and not len(group):
            # No observation in either view, e.g. session break. Never invent a minute.
            continue
        result=minute_check(t,group,row,point,display_grid=True)
        for field in result:
            if field in ("NO_EVIDENCE","INVALID_TIME","INVALID_QUOTE","INVALID_MINUTE"):
                gaps=True
            elif field!="COUNT_DIFFERENCE":
                issues.append((t,field))
        # Raw tick counts and provider bar volume have different conventions.
        # Both are retained. D1 versus M1 volume equality is still mandatory.
    return issues,gaps


class Watch:
    def __init__(self,c,source,now):
        self.c,self.source,self.now=c,source,now
        schema(c)
        previous=c.execute("SELECT stamp,since FROM feed_events WHERE kind='POLL' ORDER BY stamp DESC LIMIT 1").fetchone()
        prior=previous[0] if previous else now-86400
        if prior>now or now-prior>30*86400:
            raise ValueError("RECONNECT_INCOMPLETE")
        counter=sleep_counter()
        floor=int(prior//60)*60
        events=[]
        if not previous:
            events.append((now,"BOOTSTRAP",floor))
        elif now-prior>=300:
            events.append((now,"GAP",floor))
        if previous and counter is not None and previous[1] is not None and abs(counter-previous[1])>1:
            events.append((now,"STANDBY",floor))
        logs,self.company=source.journal()
        self.server=None
        today=datetime.fromtimestamp(now).date()
        first=datetime.fromtimestamp(prior).date()
        # Re-read overlapping journal days for delayed terminal writes.
        for i in range(max(3,(today-first).days+1)):
            date=today-timedelta(days=i)
            path=logs/(date.strftime("%Y%m%d")+".log")
            if not path.is_file():
                continue
            text=path.read_text(encoding="utf-16-le")
            names=re.findall(r"authorized on ([\w.-]+) through",text)
            if names and not self.server:
                self.server=names[-1]
            if date < first-timedelta(days=1):
                continue
            start=datetime.combine(date,datetime.min.time()).astimezone()
            stop=datetime.combine(date,datetime.max.time()).astimezone()
            for dt,kind in incidents([path],start.tzinfo,start,stop):
                t=dt.timestamp()
                if t<=now:
                    events.append((t,kind,int(t//60)*60-60))
        if not self.server:
            raise ValueError("RECONNECT_INCOMPLETE")
        self.begin(events,counter)

    def begin(self,events,counter):
        with self.c:
            for t,kind,first in events:
                new=self.c.execute("INSERT OR IGNORE INTO feed_events VALUES(?,?,?)",(t,kind,first))
                if new.rowcount and kind in ("LOSS","SYNC"):
                    # A delayed journal write can predate the latest processed event.
                    self.c.execute("UPDATE feed_cursor SET through=min(through,?)",(first,))
            self.c.execute("INSERT OR IGNORE INTO feed_events VALUES(?,?,?)",(self.now,"POLL",counter))

    def check(self,key,broker,point,now):
        c=self.c
        prev=c.execute("SELECT event,start,through FROM feed_cursor WHERE symbol=?",(key,)).fetchone()
        event,first=c.execute("""SELECT max(stamp),min(since) FROM feed_events
            WHERE kind!='POLL' AND stamp>?""",(prev[0] if prev else 0,)).fetchone()
        if not event and not prev:
            raise ValueError("RECONNECT_INCOMPLETE")
        if prev and not event:
            event,first=prev[0],prev[1]
        elif prev:
            first=min(first,prev[2])
        finish=int(now//60)*60
        start=first if not prev or event!=prev[0] else prev[2]
        if start>finish or finish-start>30*86400:
            raise ValueError("RECONNECT_INCOMPLETE")
        daily=self.source.daily(broker,35)
        history,opening,_,volumes=_daily(daily,point,now)
        prior=c.execute("SELECT opening FROM sessions WHERE symbol=?",(key,)).fetchone()
        if prior and prior[0]<opening and (not prev or prev[2]<=opening):
            start=min(start,prior[0])
        if start<finish:
            # After a witness transition recheck the entire affected previous
            # candle, including minutes already examined while it was forming.
            if start<opening:
                start=max((t for t in history if t<=start),default=start)
            if start<min(history):
                raise ValueError("RECONNECT_INCOMPLETE")
            minutes=self.source.minutes(broker,int((now-start)//60)+5)
            if not len(minutes) or minutes[-1]["time"]>now:
                raise ValueError("RECONNECT_INCOMPLETE")
            selected=minutes[(minutes["time"]>=start)&(minutes["time"]<finish)]
            conflicts=[]
            incomplete=False
            for left in range(start,finish,86400):
                right=min(finish,left+86400)
                ticks=self.source.ticks(broker,left,right)
                section=selected[(selected["time"]>=left)&(selected["time"]<right)]
                issues,gaps=compare(left,right,section,ticks,point)
                conflicts.extend(issues)
                incomplete |= gaps
                save(c,key,left,right,now,daily[:-1],section,ticks,issues)
            if conflicts:
                if not incomplete:
                    with c:
                        c.execute("INSERT OR REPLACE INTO feed_cursor VALUES(?,?,?,?)",
                                  (key,event,first,finish))
                raise ValueError("RECONNECT_CONFLICT")
            roll={int(r["time"]):[*_price(r,point),int(r["tick_volume"])] for r in selected}
            for t,end in zip(history,[*list(history)[1:],opening]):
                if start<=t and end<=finish and _aggregate(roll,t,end)!=[*history[t],volumes[t]]:
                    incomplete=True
            if incomplete and not conflicts:
                raise ValueError("RECONNECT_INCOMPLETE")
            with c:
                c.execute("INSERT OR REPLACE INTO feed_cursor VALUES(?,?,?,?)",
                          (key,event,first,finish))
        if held(c,key):
            raise ValueError("RECONNECT_CONFLICT")

"""Durable handoff. Account session_inputs/runtime_open are authoritative receipts."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
import uuid
from pathlib import Path
import sqlite3
import time

from .engine import INACTIVE, instant, encode
from .scheduler import POINTS, initialization
from ..market_data.market_cache import load, date
from ..backup import backup, verify_backup
from ..recovery import validate, writer


def stamp(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat().replace("+00:00","Z")


def eligible(samples, clock, tested, now):
    if not clock or not tested or len(samples)<3:
        return False
    times=[]
    series=None
    for report in samples[-3:]:
        times.append(instant(report["observed"]).timestamp())
        rows=report["instruments"]
        if (report["status"]!="CONNECTED" or len(rows)!=28 or
            {r["symbol"] for r in rows}!=set(POINTS)):
            return False
        fingerprints={(r["symbol"],r.get("broker"),r.get("history_digest")) for r in rows}
        if series is not None and fingerprints!=series:
            return False
        series=fingerprints
        for r in rows:
            if r.get("reconnect_check") and not r.get("receipts_verified"):
                return False
            if not (r.get("broker") and r.get("history_digest") and r["status"]=="READY" and r["compatible"] and r["warm"]
                    and r["session_check"]=="COMPLETE" and not r["revision_block"]
                    and 0<=times[-1]-r["source_utc"]<=300
                    and r["decision_fx"]=="OK" and r["mark_fx"]=="OK"):
                return False
            if r["symbol"] in {"CADJPY","XAGUSD","GBPAUD","USDJPY"} and r["revision"]!="APPROVED":
                return False
    return times[0]<times[1]<times[2] and 0<=now-times[-1]<60 and now-times[0]<600


def activate(root, samples, clock, tested, confirmation):
    if confirmation!="START SIMULATED OBSERVATION" or not eligible(samples,clock,tested,time.time()):
        raise PermissionError("activation blocked")
    target=root/"paper.db"
    path=root/("initialization-"+uuid.uuid4().hex+".db")
    with writer(root/"activation"):
        if any(Path(str(target)+ext).exists() for ext in ("","-wal","-shm","-journal")):
            raise FileExistsError("existing account")
        with closing(sqlite3.connect(root/"feed.sqlite")) as cache:
            cache.execute("BEGIN IMMEDIATE")
            initialization(cache,path,samples[-1]["instruments"])
        folder=backup(path,root/"backups",INACTIVE)
        verify_backup(folder,INACTIVE)
        with writer(path), closing(sqlite3.connect(path)) as db:
            financial=validate(path,INACTIVE)["financial"]
            if financial["ending_equity_usd"]!=100000 or financial["open_positions"] or financial["fills"]:
                raise ValueError("flat initialization required")
            now=time.time()
            if not eligible(samples,clock,tested,now):
                raise PermissionError("expired readiness")
            ts=stamp(now)
            body=dict(dataset=db.execute("SELECT checksum FROM runtime_seed").fetchone()[0],
                      evidence=encode(samples)[1],backup=folder.name)
            with db:
                db.execute("INSERT INTO runtime_events(ts,kind,body) VALUES (?,'activation',?)",
                           (ts,encode(body)[0]))
                db.execute("UPDATE runtime_control SET start_utc=?,mode='PAPER_ACTIVE'",(ts,))
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        validate(path,INACTIVE)
        os.link(path,target)
        path.unlink()


def deliver(root, rt, report, api, offline=False, clock=time.time):
    """Drain confirmed local sessions, then read fresh quotes after financial decisions."""
    rows={r["symbol"]:r for r in report["instruments"]}
    if not rows or any(not r.get("opening_ts") or r.get("revision_block") or
        r.get("session_check")!="COMPLETE" for r in rows.values()):
        return "data hold"
    with closing(sqlite3.connect(root/"monitor.sqlite")) as queue, closing(
            sqlite3.connect(root/"feed.sqlite")) as feed:
        histories={s:load(feed,s+"|"+r["broker"]) for s,r in rows.items()}
        current={s:r["opening_ts"] for s,r in rows.items()}
        def ack(symbols,d):
            with queue:
                for s in symbols:
                    queue.execute("UPDATE delivery SET processed=coalesce(processed,?) WHERE symbol=? "
                                  "AND date(opening,'unixepoch')=?",(stamp(clock()),s,d))
        def quote(s):
            tick,status=api.quote(rows[s]["broker"],None,300)
            if status!="READY":
                return []
            return [dict(bid=tick["bid"],ask=tick["ask"],source=stamp(tick["source_utc"]),seen=stamp(clock()))]
        def confirmed(day):
            closes={}
            for s in day["opens"].keys()-day.get("closes",{}).keys():
                for t,(o,h,l,c,spread) in histories.get(s,{}).items():
                    if str(date(t))==day["date"]:
                        if o!=day["opens"][s]["open"]:
                            raise ValueError("opening revision")
                        closes[s]=dict(bid=c,ask=c+spread,low=l,high=h)
            return closes

        while True:
            deferred=rt.deferred()
            for prior in deferred:
                ready=confirmed(prior)
                if ready:
                    rt.advance_local(prior,ready,stamp(clock()))
                    break
            else:
                ready=None
            if ready:
                continue
            pending=rt.c.execute("SELECT raw FROM runtime_open WHERE id=1").fetchone()
            day=json.loads(pending[0]) if pending else None
            upcoming={}
            for s,t in current.items():
                last=rt.coord.instruments[s].dates[-1]
                for prior in deferred:
                    if s in prior["opens"]:
                        last=max(last,prior["date"])
                if day and s in day["opens"]:
                    last=day["date"]
                for opening in [*histories[s],t]:
                    if str(date(opening))>last:
                        upcoming.setdefault(opening,[]).append(s)
                        break
            if day:
                d=day["date"]
                ack(day["opens"],d)
                local={s:k for k,syms in upcoming.items() if str(date(k))==d for s in syms}
                # Retry previously missed risk reduction before allocating a
                # new batch. Already committed retries need no further quotes.
                followups=day.get("followups",[])
                closed={s for f in followups if f.get("kind")!="opening" for s in f["opens"]}
                for batch in [day,*followups]:
                    for miss in batch["misses"]:
                        k=miss["symbol"]
                        if (miss.get("exit_due") and k not in closed and k in rows
                                and rows[k]["status"]=="READY" and str(date(current[k]))==d):
                            for tick in quote(k):
                                rt.overdue_quote(k,tick,stamp(clock()))
                if not local:
                    closes=confirmed(day)
                    if len(closes)!=len(day["opens"]) and not upcoming:
                        return "awaiting successor"
                    advancing={s for syms in upcoming.values() for s in syms}
                    if advancing.intersection(day["opens"])-closes.keys():
                        return "missing predecessor"
                    if deferred or len(closes)!=len(day["opens"]):
                        rt.advance_local(day,closes,stamp(clock()))
                    else:
                        rt.completed(d,closes,stamp(clock()))
                    continue
            else:
                if not upcoming:
                    return "caught up"
                d=str(date(min(upcoming)))
                local={s:k for k,syms in upcoming.items() if str(date(k))==d for s in syms}
            # Only a shared opening instant permits common post-exit sizing.
            # In particular, an older expired window cannot expire a later one.
            t=min(local.values())
            group=sorted(s for s in local if local[s]==t)
            if any(s in prior["opens"] and s not in prior["closes"] for prior in deferred for s in group):
                return "missing predecessor"
            more=len(group)<len(local)
            past=all(current[s]!=local[s] for s in group)
            blocked=[s for s in group if rows[s]["status"]!="READY"]
            if blocked and not past and clock()-t<300:
                return "awaiting validation"
            refs={}
            for s in group:
                if local[s] in histories[s]:
                    refs[s]=histories[s][local[s]][0]
                else:
                    bar=api.daily(rows[s]["broker"],1)[-1]
                    if int(bar["time"])!=local[s] or not 0<float(bar["open"])<float("inf"):
                        raise ValueError("rollover during observation")
                    refs[s]=float(bar["open"])
            decision=stamp(clock())
            ticks={s:quote(s) for s in group if s not in blocked and current[s]==local[s]}
            if not past and clock()-t<300 and any(not v for v in ticks.values()):
                return "awaiting executable quotes"
            execution=stamp(clock())
            result=rt.opening(d,refs,ticks,scheduled=stamp(t),decision=decision,execution=execution,
                              local_openings={s:stamp(t) for s in group},
                              offline=offline or past or clock()-t>=300,invalid_fx=blocked)
            if result!="ok":
                return result
            ack(group,d)
            if not past and not more:
                return "opened"

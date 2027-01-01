"""Observed-session polling without any account handle in the terminal path."""
from contextlib import closing
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time

from . import Mode, gate
from .engine import initialize, encode
from ..database import utc_now
from ..market_data.mt5_adapter import Adapter
from ..market_data.audit import inspect
from ..market_data.market_cache import date, load, open_cache, last_check
from ..market_data.readiness import decision, digest
from ..market_data.reconnect import Watch, held, schema
from ..market_data.receipts import verify_links
from ..recovery import writer
from scripts.run_backtest import POINTS, LOT_UNITS


def initialization(cache, target, readiness):
    """Stage a flat inactive account only from a fully reviewed dataset."""
    if {r["symbol"] for r in readiness if r["status"]=="READY"} != set(POINTS):
        raise ValueError("unresolved readiness")
    if not verify_links(cache) and any(r.get("reconnect_check") for r in readiness):
        raise ValueError("missing initialization receipts")
    history={}
    for row in readiness:
        s=row["symbol"]
        key=s+"|"+row["broker"]
        if held(cache,key):
            raise ValueError("unresolved reconnect evidence")
        bars=load(cache,key)
        check=last_check(cache,key)
        if check and check[0]!="FINALIZED":
            raise ValueError("unconfirmed history")
        if row.get("history_digest")!=digest(bars):
            raise ValueError("history changed since readiness")
        state=decision(cache,key,bars)
        if s in {"GBPAUD","USDJPY","XAGUSD","CADJPY"} and state!="APPROVED":
            raise ValueError("required operator approval missing")
        if (state=="REVIEW_REQUIRED" or
                cache.execute("SELECT 1 FROM revisions WHERE symbol=?",(key,)).fetchone()):
            raise ValueError("unresolved revision")
        history[s]=[[str(date(t)),v[0],v[3],v[4]] for t,v in bars.items()]
    return initialize(target,history,encode(history)[1])


def publish(path, report):
    path=Path(path)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report,indent=2,allow_nan=False))
    tmp.replace(path)


class Monitor:
    def __init__(self, root, terminal=None, mode=Mode.PAPER_INACTIVE, api=None):
        self.mode=gate(mode)
        self.root=Path(root)
        self.root.mkdir(parents=True,exist_ok=True)
        self.terminal=terminal
        self.api=api

    def poll(self):
        with writer(self.root/"monitor"):
            with closing(sqlite3.connect(self.root/"monitor.sqlite")) as db:
                db.execute("CREATE TABLE IF NOT EXISTS health(ts TEXT,mode TEXT,status TEXT,ready INTEGER)")
                db.execute("CREATE TABLE IF NOT EXISTS observations(symbol TEXT,opening INTEGER,observed TEXT,"
                           "signal INTEGER,status TEXT,PRIMARY KEY(symbol,opening))")
                db.execute("""CREATE TABLE IF NOT EXISTS delivery(
                    symbol TEXT,opening INTEGER,validated TEXT,processed TEXT,expired TEXT,
                    baseline INTEGER,PRIMARY KEY(symbol,opening))""")
                rows=[]
                status="INACTIVE"
                transitions=[]
                if self.mode in (Mode.DIAGNOSTIC,Mode.DRY_RUN):
                    status="TERMINAL_DISCONNECTED"
                    try:
                        with closing(self.api or Adapter()) as api:
                            if api.connect(self.terminal):
                                with closing(open_cache(self.root/"feed.sqlite")) as cache:
                                    if isinstance(api,Adapter):
                                        watch=Watch(cache,api,time.time())
                                        bound=verify_links(cache,(watch.company,watch.server))
                                        rows=inspect(api,POINTS,LOT_UNITS,{},None,300,cache,True,watch=watch,
                                                     verified_feed=bound)
                                        for row in rows:
                                            row["receipts_verified"]=bound
                                    else:
                                        rows=inspect(api,POINTS,LOT_UNITS,{},None,300,cache,True)
                                    for r in rows:
                                        if r.get("broker") and r.get("warm"):
                                            key=r["symbol"]+"|"+r["broker"]
                                            r["history_digest"]=digest(load(cache,key))
                                status="CONNECTED" if all(r["status"]!="TERMINAL_DISCONNECTED"
                                                          for r in rows) else "DEGRADED"
                    except (ValueError, KeyError, TypeError, sqlite3.Error):
                        rows=[dict(symbol=s,status="EVIDENCE_REQUIRED",revision_block=True) for s in POINTS]
                        status="DEGRADED"
                    except (ConnectionError, ImportError, OSError):
                        status="TERMINAL_DISCONNECTED"
                    if status=="TERMINAL_DISCONNECTED" and self.api is None:
                        with closing(open_cache(self.root/"feed.sqlite")) as cache,cache:
                            schema(cache)
                            missed=time.time()
                            cache.execute("INSERT OR IGNORE INTO feed_events VALUES(?,?,?)",
                                          (missed,"OFFLINE",int(missed//60)*60-300))
                elif self.mode==Mode.RECOVERY_REQUIRED:
                    status="RECOVERY_REQUIRED"
                for r in rows:
                    for k,value in list(r.items()):
                        if isinstance(value,float) and not math.isfinite(value):
                            r[k]=None
                            if r["status"]=="READY":
                                r["status"]="INVALID_BAR"
                ready=sum(r["status"]=="READY" for r in rows)
                with db:
                    for r in rows:
                        opening=r.get("opening_ts")
                        if not opening:
                            continue
                        prior=db.execute("SELECT max(opening) FROM observations WHERE symbol=?",
                                         (r["symbol"],)).fetchone()[0]
                        if prior is None or opening>prior:
                            db.execute("INSERT INTO observations VALUES (?,?,?,?,?)",
                                (r["symbol"],opening,utc_now(),r.get("signal") if prior else None,r["status"]))
                            db.execute("UPDATE delivery SET expired=? WHERE symbol=? AND opening<? "
                                       "AND expired IS NULL AND processed IS NULL",
                                       (utc_now(),r["symbol"],opening))
                        key=(r["symbol"],opening)
                        if prior and opening<prior:
                            continue
                        db.execute("INSERT OR IGNORE INTO delivery(symbol,opening,baseline) VALUES(?,?,?)",
                                   (*key,int(prior is None or prior==opening)))
                        if r["status"]=="READY" and r.get("session_check")=="COMPLETE":
                            changed=db.execute("UPDATE delivery SET validated=? WHERE symbol=? AND opening=? "
                                               "AND validated IS NULL AND expired IS NULL AND baseline=0",
                                               (utc_now(),*key))
                            if changed.rowcount:
                                transitions.append(r["symbol"])
                        r["validated"],r["processed"],r["expired"]=db.execute(
                            "SELECT validated,processed,expired FROM delivery WHERE symbol=? AND opening=?",key).fetchone()
                    db.execute("INSERT INTO health VALUES (?,?,?,?)",(utc_now(),self.mode.value,status,ready))
                result=dict(mode=self.mode.value,observed=datetime.now(timezone.utc).isoformat(),status=status,ready=ready,
                    transitions=transitions,instruments=rows)
                publish(self.root/"health.json",result)
                return result

    def run(self,stop,interval=60):
        if interval<=0:
            raise ValueError("positive interval required")
        while not stop.is_set():
            self.poll()
            stop.wait(interval)


def consume(runtime, events, stop):
    """Only for the isolated simulator. No terminal objects cross this boundary."""
    try:
        for kind, payload in events:
            if stop.is_set():
                break
            if kind=="open":
                runtime.opening(**payload)
            elif kind=="quote":
                runtime.overdue_quote(**payload)
            elif kind=="completed":
                runtime.completed(**payload)
            elif kind in ("pause","resume","suspend"):
                runtime.control(kind)
            elif kind in ("disconnected","weekend","shutdown"):
                runtime.event(kind,payload)
                if kind=="shutdown":
                    break
            else:
                raise ValueError("unknown event")
    finally:
        runtime.close()

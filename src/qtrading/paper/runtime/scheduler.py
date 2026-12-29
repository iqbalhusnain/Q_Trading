"""Observed-session polling without any account handle in the terminal path."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from . import Mode, gate
from .engine import initialize, encode
from ..database import utc_now
from ..market_data.mt5_adapter import Adapter
from ..market_data.audit import inspect
from ..market_data.market_cache import date, load, open_cache
from ..market_data.readiness import decision
from ..recovery import writer
from scripts.run_backtest import POINTS, LOT_UNITS


def initialization(cache, target, readiness):
    """Stage a flat inactive account only from a fully reviewed dataset."""
    if {r["symbol"] for r in readiness if r["status"]=="READY"} != set(POINTS):
        raise ValueError("unresolved readiness")
    history={}
    for row in readiness:
        s=row["symbol"]
        key=s+"|"+row["broker"]
        bars=load(cache,key)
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
                rows=[]
                status="INACTIVE"
                transitions=[]
                if self.mode in (Mode.DIAGNOSTIC,Mode.DRY_RUN):
                    status="TERMINAL_DISCONNECTED"
                    try:
                        with closing(self.api or Adapter()) as api:
                            if api.connect(self.terminal):
                                with closing(open_cache(self.root/"feed.sqlite")) as cache:
                                    rows=inspect(api,POINTS,LOT_UNITS,{},None,300,cache,True)
                                status="CONNECTED" if all(r["status"]!="TERMINAL_DISCONNECTED"
                                                          for r in rows) else "DEGRADED"
                    except (ConnectionError, ImportError, OSError):
                        status="TERMINAL_DISCONNECTED"
                elif self.mode==Mode.RECOVERY_REQUIRED:
                    status="RECOVERY_REQUIRED"
                ready=sum(r["status"]=="READY" for r in rows)
                with db:
                    for r in rows:
                        opening=r.get("opening_ts")
                        if not opening or r.get("session_check")!="COMPLETE":
                            continue
                        prior=db.execute("SELECT max(opening) FROM observations WHERE symbol=?",
                                         (r["symbol"],)).fetchone()[0]
                        if prior is None or opening>prior:
                            db.execute("INSERT INTO observations VALUES (?,?,?,?,?)",
                                (r["symbol"],opening,utc_now(),r.get("signal") if prior else None,r["status"]))
                            if prior:
                                transitions.append(r["symbol"])
                    db.execute("INSERT INTO health VALUES (?,?,?,?)",(utc_now(),self.mode.value,status,ready))
                result=dict(mode=self.mode.value,observed=utc_now(),status=status,ready=ready,
                    transitions=transitions,instruments=[{k:r.get(k) for k in
                    ("symbol","status","last","warm","signal","decision_fx","mark_fx")} for r in rows])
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

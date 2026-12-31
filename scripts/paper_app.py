"""Local-only paper console. The HTTP server never accepts paths or broker commands."""
import argparse
import hashlib
import math
from contextlib import closing
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import logging
import re
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
import psutil

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from qtrading.paper.runtime.scheduler import Monitor, Adapter, POINTS, publish
from qtrading.paper.runtime.engine import Runtime, INACTIVE, LAB
from qtrading.paper.runtime.bridge import deliver, eligible, activate, stamp
from qtrading.paper.runtime.report import snapshot
from qtrading.paper.recovery import validate, writer
from qtrading.paper.backup import backup, restore, verify_backup
from qtrading.paper.market_data.market_cache import date, load

ASSETS=ROOT/"src/qtrading/paper/app"
HOME=Path.home()/".qtrading"/"paper-console"
URL="http://127.0.0.1:8765"


def build_digest():
    digest=hashlib.sha256()
    paths=[*ROOT.glob("src/qtrading/**/*.py"),*ASSETS.glob("*"),ROOT/"requirements-paper.txt",
           *ROOT.glob("scripts/*.py"),ROOT/"docs/PAPER_TRADING_PROTOCOL_V1.md"]
    for path in sorted(set(paths)):
        if path.is_file():
            digest.update(path.relative_to(ROOT).as_posix().encode())
            digest.update(path.read_bytes().replace(b"\r\n",b"\n"))
    return digest.hexdigest()


def qualified():
    try:
        result=json.loads((ROOT/"results/paper_trading_3f5_remediation/acceptance_summary.json").read_text())
        return (result["engineering"]=="PASS" and result["build"]==build_digest()
                and result["tests"]==result["passed"]>0 and result["browser_failed"]==0)
    except (KeyError,ValueError,OSError):
        return False


def read(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    return db


def synchronized():
    try:
        q=subprocess.run(["w32tm","/query","/status","/verbose"],capture_output=True,timeout=5)
        text=q.stdout.decode(errors="replace")
        if (q.returncode or "Leap Indicator: 0" not in text or "Local CMOS" in text or
                not re.search(r"Last Sync Error:\s*0\b",text) or
                not re.search(r"Stratum:\s*(?:[1-9]|1[0-5])\b",text) or
                "Source:" not in text or "Last Successful Sync Time:" not in text):
            return False
        check=subprocess.run(["w32tm","/stripchart","/computer:time.windows.com","/samples:3","/dataonly"],
                             capture_output=True,timeout=15)
        offsets=re.findall(r"([+-]\d+\.\d+)s",check.stdout.decode(errors="replace"))
        return check.returncode==0 and len(offsets)==3 and all(abs(float(x))<1 for x in offsets)
    except (OSError,subprocess.TimeoutExpired):
        return False


class Console:
    def __init__(self,root,lab=False):
        self.root=root
        root.mkdir(parents=True,exist_ok=True)
        self.lab=lab
        self.run=LAB if lab else INACTIVE
        self.db=root/("sample.db" if lab else "paper.db")
        self.store=root/"backups"
        self.started=time.monotonic()
        self.stop=threading.Event()
        self.wake=threading.Event()
        self.lock=threading.RLock()
        self.token=secrets.token_hex(32)
        self.samples=[]
        self.health=dict(status="OFFLINE" if lab else "WAITING",ready=0,instruments=[])
        self.clock=False
        self.error=""
        self.task="Inactive"
        self.last=None
        self.last_check=None
        self.last_sync=None
        self.last_poll=None
        self.next_poll=None
        self.inventory={}
        self.offline=True
        self.tested=qualified() and not lab
        self.terminal=os.environ.get("QTRADING_TERMINAL",r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe")
        self.state=root/"controls.json"
        self.controls=json.loads(self.state.read_text()) if self.state.exists() else dict(paused=False,suspended=False)
        if self.db.exists():
            try:self.verify()
            except Exception:self.task="Recovery required"

    def verify(self):
        try:
            self.last=validate(self.db,self.run)["financial"]
            self.last_check=stamp(time.time())
        except Exception:
            self.controls["suspended"]=True
            publish(self.state,self.controls)
            self.last=None
            self.error="Independent verification failed. Recovery required."
            logging.exception("verification")
            raise

    def poll(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.next_poll=None
                self.task="Synchronizing"
                report=Monitor(self.root,self.terminal,"DRY_RUN").poll()
                self.clock=synchronized()
                with self.lock:
                    self.health=report
                    self.samples=(self.samples+[report])[-3:]
                    self.task="Monitoring"
                    if not self.controls["suspended"]:
                        self.error=""
                    connected=report["status"]=="CONNECTED"
                    if connected:
                        self.last_sync=report["observed"]
                    if self.last_poll is not None and time.time()-self.last_poll>300:
                        self.offline=True
                    self.last_poll=time.time()
                    if self.db.exists() and not self.controls["suspended"]:
                        with closing(read(self.db)) as c:
                            active=c.execute("SELECT mode FROM runtime_control").fetchone()[0]=="PAPER_ACTIVE"
                        if active and connected and self.clock and qualified() and not self.stop.is_set():
                            with closing(Adapter()) as api:
                                if not api.connect(self.terminal):
                                    raise ConnectionError
                                with closing(Runtime(self.db,self.store,prospective=True)) as runtime:
                                    if self.controls["paused"] and not runtime.check():
                                        runtime.control("pause")
                                    self.task=deliver(self.root,runtime,report,api,self.offline)
                                self.verify()
                    self.offline=not (connected and self.clock)
            except Exception as exc:
                self.error=type(exc).__name__+" during synchronization. Inspect local log."
                self.task="Retry pending"
                self.offline=True
                self.samples=[]
                logging.exception("poll")
            self.next_poll=stamp(time.time()+60)
            self.wake.wait(60)

    def action(self,command,phrase=""):
        with self.lock:
            logging.info("operator %s",command)
            if command=="shutdown":
                self.stop.set()
                self.wake.set()
            elif command in ("refresh","readiness") and not self.lab:
                if self.task=="Synchronizing":
                    return "Synchronization already running"
                self.wake.set()
            elif command=="activate":
                if self.lab or any(self.controls.values()) or self.db.exists() or self.task!="Monitoring":
                    raise PermissionError
                activate(self.root,self.samples,self.clock and synchronized(),self.tested and qualified(),phrase)
                self.verify()
            elif command in ("pause","resume","suspend"):
                if self.controls["suspended"]:
                    raise PermissionError
                self.controls["paused"]=command!="resume"
                self.controls["suspended"]=command=="suspend"
                publish(self.state,self.controls)
                if self.db.exists():
                    with closing(Runtime(self.db,prospective=not self.lab)) as rt:
                        rt.control(command)
            elif command=="verify" and self.db.exists():
                self.verify()
            elif command=="backup" and self.db.exists():
                self.verify()
                backup(self.db,self.store,self.run)
            elif command=="verify_backups":
                for path in self.store.glob("paper-*"):
                    try:
                        verify_backup(path,self.run)
                        self.inventory[path.name]="Verified "+stamp(time.time())
                    except Exception:
                        self.inventory[path.name]="INVALID"
                if "INVALID" in self.inventory.values():
                    return "Backup integrity failure. Inspect inventory."
            elif command=="restore" and phrase=="RESTORE COPY":
                folder=sorted(self.store.glob("paper-*"))[-1]
                restore(folder,self.root/"restored"/(uuid.uuid4().hex+".db"),self.run)
                return "Verified isolated copy in restored"
            else:
                raise PermissionError
            return command+" accepted"

    def report(self):
        with self.lock:
            snap={}
            if self.db.exists() and self.last:
                snap=snapshot(self.db)
                with closing(read(self.db)) as db:
                    states={r[0]:json.loads(r[1])["state"] for r in db.execute("SELECT symbol,state_json FROM strategy_states")}
                    for pos in snap["positions"]:
                        k=pos["symbol"]
                        st=states[k]
                        for attr in ("state","entry_timestamp","parent_trade_id","remaining_holding_bars","scheduled_exit_bar"):
                            pos[attr]=st.get(attr)
                        if st.get("entry_bar") is not None:
                            pos["bars"]=st["last_processed_completed_bar"]-st["entry_bar"]+1
                        mark=db.execute("SELECT * FROM position_marks WHERE symbol=? ORDER BY id DESC LIMIT 1",(k,)).fetchone()
                        if mark and mark["position_quantity"]==pos["quantity"] and mark["ts_utc"]>=pos["updated_at_utc"]:
                            pos.update(liquidation=mark["liquidation_mark"],unrealized_usd=mark["unrealized_pnl_usd"],
                                notional_usd=abs(pos["quantity"]*pos["multiplier"]*mark["liquidation_mark"]*mark["quote_to_usd_rate"]))
                    prices={}
                    for raw, in db.execute("SELECT inputs_json FROM session_inputs UNION ALL SELECT raw FROM runtime_open"):
                        batch=json.loads(raw)
                        for part in [batch,*batch.get("followups",[])]:
                            for symbol,opening in part["opens"].items():
                                if "ask" in opening:
                                    prices[symbol,part["execution"]]=opening["ask"]-opening["bid"]
                    for event in snap["timing"]:
                        event["spread"]=prices.get((event["symbol"],event["executed"]))
                    regimes={(r["symbol"],r["signal_bar"]):str(r["er_t"])+" / "+str(r["vol_t"])
                             for r in snap["signals"]}
                    for parent in snap["completed"]:
                        # A separate reversal-close posting exists only for a flip.
                        if parent["flip_execution_bar"] is None:
                            parent["realized_reversal_pnl_usd"]=parent["total_return_usd"]
                        signal=parent["signal_bar"]
                        if signal is None and parent["original_entry_bar"] is not None:
                            signal=parent["original_entry_bar"]-1
                        parent["regime"]=regimes.get((parent["symbol"],signal),"Unknown")
                        if parent["original_allocated_usd"]:
                            parent["parent_return_pct"]=100*parent["total_return_usd"]/parent["original_allocated_usd"]
                    snap["quarantine"]=[dict(r) for r in db.execute("SELECT * FROM accounting_incidents")]
                    snap["events"]=[dict(r) for r in db.execute("SELECT ts,kind FROM runtime_events ORDER BY id DESC LIMIT 80")]
                    snap["fills"]=[dict(r) for r in db.execute("SELECT symbol,parent_id,execution_ts_utc,side,qty,price,realized_pnl_usd FROM fills ORDER BY id")]
            backups=[p.name for p in sorted(self.store.glob("paper-*"),reverse=True)]
            rows=self.health["instruments"] or [dict(symbol=k,status="NO DATA") for k in POINTS]
            rows=[dict(r,age_now=round(time.time()-r["source_utc"],2) if r.get("source_utc") else None) for r in rows]
            issues=[]
            if (self.root/"monitor.sqlite").exists():
                with closing(read(self.root/"monitor.sqlite")) as c:
                    issues=[dict(r) for r in c.execute("SELECT * FROM health WHERE status!='CONNECTED' OR ready<28 ORDER BY rowid DESC LIMIT 30")]
            return dict(last_check=self.last_check,last_sync=self.last_sync,next_poll=self.next_poll,
                inventory=self.inventory,tested=self.tested,issues=issues,lab=self.lab,account=snap,market=rows,connection=self.health["status"],
                ready=self.health["ready"],operational=eligible(self.samples,self.clock,self.tested,time.time()) and not any(self.controls.values()),
                observed=self.health.get("observed"),error=self.error,clock=self.clock,controls=self.controls,
                task=self.task,uptime=int(time.monotonic()-self.started),verified=self.last,backups=backups,
                ram=round(psutil.Process().memory_info().rss/1048576,1),heartbeat=stamp(time.time()))

    def history(self,k):
        if k not in POINTS or self.lab or not (self.root/"feed.sqlite").exists():
            return []
        import numpy as np
        from qtrading.paper.indicators import zscore_at, efficiency_ratio_at, vol_at
        from qtrading.paper.strategy_c import StrategyCInstrument
        name=next((r["broker"] for r in self.health["instruments"] if r["symbol"]==k and "broker" in r),k)
        with closing(read(self.root/"feed.sqlite")) as c:
            bars=load(c,k+"|"+name)
        p=np.array([v[3] for v in bars.values()])
        inst=StrategyCInstrument(k)
        inst.er=[efficiency_ratio_at(p,i) for i in range(len(p))]
        inst.vol=[vol_at(p,i) for i in range(len(p))]
        return [dict(date=str(date(t)),price=float(p[i]),z=float(zscore_at(p,i)),
                    trend=int(inst._regime_at(i)[0]),vol=int(inst._regime_at(i)[1]))
                for i,t in enumerate(bars) if i>=max(100,len(p)-180) and math.isfinite(zscore_at(p,i))]


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass

    def send(self,data,mime="application/json",status=200):
        if not isinstance(data,bytes):
            data=json.dumps(data,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self,post):
        c=self.server.console
        origin=self.headers.get("Origin",URL)
        if self.headers.get("Host")!=URL[7:] or origin!=URL or self.headers.get("Sec-Fetch-Site")=="cross-site":
            return self.send({},status=403)
        if post:
            with c.lock:
                if (self.headers.get("X-Paper")!=c.token or self.headers.get("Origin")!=URL
                        or self.path!="/command" or not 0<int(self.headers.get("Content-Length",0))<=512):
                    return self.send({},status=403)
                c.token=secrets.token_hex(32)
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                return self.send(dict(message=c.action(data["command"],data.get("phrase"))))
        if self.path=="/state":
            return self.send(dict(**c.report(),token=c.token))
        if self.path.startswith("/history/"):
            return self.send(c.history(self.path.split("/")[-1]))
        if self.path in ("/parents.csv","/parents.xlsx"):
            fields="symbol parent_id opened_at_utc closed_at_utc original_direction original_allocated_usd realized_reversal_pnl_usd momentum_pnl_usd total_return_usd parent_return_pct regime".split()
            records=[fields]+[[r.get(k) for k in fields] for r in c.report()["account"].get("completed",[])]
            if self.path.endswith(".csv"):
                f=io.StringIO()
                csv.writer(f).writerows(records)
                return self.send(f.getvalue().encode(),"text/csv")
            from openpyxl import Workbook
            w=Workbook()
            for r in records:w.active.append(r)
            f=io.BytesIO()
            w.save(f)
            return self.send(f.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if self.path in ("/","/app.js","/style.css"):
            return self.send((ASSETS/(self.path[1:] or "index.html")).read_bytes(),
                             {"/":"text/html; charset=utf-8","/app.js":"text/javascript","/style.css":"text/css"}[self.path])
        return self.send({},status=404)

    def dispatch(self,post=False):
        try:self.handle_request(post)
        except PermissionError:self.send(dict(message="Blocked by safety gate"),status=409)
        except Exception:
            logging.exception("request failed")
            self.send(dict(message="Action failed. Inspect local log."),status=500)

    def do_GET(self):self.dispatch()
    def do_POST(self):self.dispatch(True)


def main():
    global URL
    parser=argparse.ArgumentParser()
    parser.add_argument("--lab",type=Path)
    parser.add_argument("--lab-port", type=int)
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--command",choices=["shutdown","backup","check"])
    args=parser.parse_args()
    if args.lab_port is not None:
        if not args.lab or args.command or not 1024<=args.lab_port<=65535:
            parser.error("port selection requires a local synthetic exercise")
        URL=f"http://127.0.0.1:{args.lab_port}"
    if args.command:
        state=json.load(urllib.request.urlopen(URL+"/state",timeout=15))
        if args.command=="check":
            print(state["task"],state["connection"],state["ready"],"/ 28 ready",state["error"])
            return
        req=urllib.request.Request(URL+"/command",json.dumps(dict(command=args.command)).encode(),
            {"Origin":URL,"X-Paper":state["token"]})
        print(json.load(urllib.request.urlopen(req,timeout=120)))
        return
    root=args.lab or HOME
    root.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(root/"console.log",maxBytes=2000000,backupCount=4)],
                        level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    with writer(root/"console"), ThreadingHTTPServer(("127.0.0.1",args.lab_port or 8765),Handler) as server:
        if not args.lab and not (root/"feed.sqlite").exists():
            source=HOME.parent/"3e-approved.sqlite"
            if source.exists():
                with closing(read(source)) as old, closing(sqlite3.connect(root/"feed.sqlite")) as new:
                    old.backup(new)
        c=server.console=Console(root,bool(args.lab))
        server.timeout=.3
        worker=threading.Thread(target=c.poll)
        if not args.lab:worker.start()
        if not args.no_browser:webbrowser.open(URL)
        try:
            while not c.stop.is_set():server.handle_request()
        finally:
            c.stop.set()
            c.wake.set()
            if worker.is_alive():worker.join()


if __name__=="__main__":
    main()

"""Exercise a disposable synthetic account on the local console port."""
import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import urllib.request as web
from urllib.error import HTTPError
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from scripts.check_paper_account import verify

PORT=int(os.environ.get("PAPER_LAB_PORT","8765"))
OUT=ROOT/"results"/("paper_trading_3f3" if PORT!=8765 else "paper_trading_3f")
URL=f"http://127.0.0.1:{PORT}"
checks=[]
def check(case,ok):
    checks.append([case,"PASS" if ok else "FAIL"])
    assert ok,case

def save(name,rows):
    with (OUT/name).open("w",newline="") as fp:
        csv.writer(fp,lineterminator="\n").writerows(rows)

def state():
    return json.load(web.urlopen(URL+"/state",timeout=20))

def post(action,key,phrase="",origin=URL):
    req=web.Request(URL+"/command",json.dumps(dict(command=action,phrase=phrase)).encode(),
                    {"Origin":origin,"X-Paper":key})
    try:return web.urlopen(req,timeout=60).status
    except HTTPError as exc:return exc.code

def exercise(folder,source):
    db=folder/"sample.db"
    with sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True) as old,sqlite3.connect(db) as c:
        check("synthetic only",old.execute("select account_run_id from account_runs").fetchone()[0]=="runtime_lab")
        old.backup(c)
        c.row_factory=sqlite3.Row
        days=[dict(r) for r in c.execute("SELECT * FROM daily_equity ORDER BY trading_date")]
    parents=[dict(r) for r in c.execute("SELECT * FROM parent_trades WHERE state='CLOSED'")]
    legs={}
    for row in c.execute("SELECT symbol,parent_id,realized_pnl_usd FROM fills ORDER BY id"):
        legs.setdefault((row[0],row[1]),[]).append(row[2])
    old.close()
    c.close()
    verified=verify(db,"runtime_lab")
    args=[sys.executable,str(ROOT/"scripts/paper_app.py"),"--lab",str(folder),"--lab-port",str(PORT),"--no-browser"]
    start=time.monotonic()
    child=subprocess.Popen(args)
    try:
        while time.monotonic()-start<90:
            assert child.poll() is None
            try:
                st=state()
                break
            except OSError:time.sleep(.1)
        boot=time.monotonic()-start
        check("startup",st["lab"] and child.poll() is None)
        check("duplicate startup",subprocess.run(args,capture_output=True,timeout=60).returncode!=0)
        check("missing token",post("pause","")==403)
        check("foreign origin",post("pause",st["token"],origin="http://other.invalid")==403)
        check("blocked activation",post("activate",st["token"],"START SIMULATED OBSERVATION")==409)
        check("replay rejected",post("pause",st["token"])==403)
        for cmd in ("pause","resume","verify","backup","verify_backups","restore"):
            check(cmd,post(cmd,state()["token"],"RESTORE COPY")==200)
        check("copy independently reconciled",verify(next((folder/"restored").glob("*.db")),"runtime_lab")==verified)
        check("entry regime links",all(r["regime"]=="2 / 2" for r in st["account"]["completed"]))
        check("parent legs",all(
            r["realized_reversal_pnl_usd"]==legs[r["symbol"],r["parent_id"]][1]
            and abs(r["realized_reversal_pnl_usd"]+(r["momentum_pnl_usd"] or 0)-r["total_return_usd"])<1e-6
            for r in st["account"]["completed"]))
        check("backup inventory verified",any(x.startswith("Verified") for x in state()["inventory"].values()))
        check("no real actions",post("trade",state()["token"])==409)
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            page=browser.new_page(viewport=dict(width=1920,height=1080))
            errors=[]
            page.on("pageerror",lambda e:errors.append(str(e)))
            start=time.monotonic()
            page.goto(URL)
            page.wait_for_selector(".plot svg")
            load=time.monotonic()-start
            for theme in ("dark","light"):
                check(theme,("light" in page.locator("body").get_attribute("class") if page.locator("body").get_attribute("class") else False)==(theme=="light"))
                page.screenshot(path=OUT/"screenshots"/(theme+".png"))
                page.locator("#theme").click()
            check("equity display",page.locator(".num").first.inner_text()==f"${verified['ending_equity_usd']:,.2f}")
            def dollars(value):
                return ("-" if value<0 else "")+"$"+format(abs(value),",.2f")

            last=days[-1]
            metrics=json.loads(last["payload_json"])
            overview=page.locator(".num").all_inner_texts()
            check("return display",overview[1]==format(last["equity_usd"]/100000-1,".2%"))
            check("daily change display",overview[2]==dollars(last["equity_usd"]-days[-2]["equity_usd"]))
            check("gross exposure display",overview[3]==dollars(metrics["gross_exposure_usd"]))
            check("cash display",dollars(last["cash_usd"]) in page.locator(".grid .box").first.inner_text())
            def figure(name):
                return page.locator(".kv").filter(has_text=name).first.locator("b").inner_text()
            for name,value in [("Starting capital",verified["initial_equity_usd"]),
                               ("Realized P&L",last["realized_pnl_usd"]),
                               ("Unrealized P&L",last["unrealized_pnl_usd"]),
                               ("Max drawdown",metrics["max_drawdown_usd"]),
                               ("Capacity",last["equity_usd"]-metrics["gross_exposure_usd"])]:
                check(name,figure(name)==dollars(value))
            page.select_option("#range","7")
            for i in range(10):
                page.locator("nav button").nth(i).click()
                check("view "+str(i),page.locator("h1").inner_text()==page.locator("nav button").nth(i).inner_text())
                if i==5:
                    values=[r["total_return_usd"] for r in parents]
                    check("expectancy",figure("Expectancy")==dollars(sum(values)/len(values)))
                    check("win rate",figure("Win rate")==format(sum(v>0 for v in values)/len(values),".2%"))
                    check("profit factor",figure("Profit factor")==format(
                        sum(v for v in values if v>0)/-sum(v for v in values if v<0),".2f"))
                    check("reversal contribution",figure("Reversal")==dollars(
                        sum(row[1] for row in legs.values())))
                    check("momentum contribution",figure("Momentum")==dollars(
                        sum(row[3] for row in legs.values() if len(row)==4)))
                if i==4:
                    page.fill("#search","EURUSD")
                    check("filter",page.locator("table").first.locator("tbody tr:visible").count()==1)
                    page.locator("th").first.click()
                    for typ in ("csv","xlsx"):
                        with page.expect_download() as dl:
                            page.get_by_text("CSV" if typ=="csv" else "Excel",exact=True).click()
                        check(typ,dl.value.path().stat().st_size>100)
            check("browser errors",not errors)
            browser.close()
        start=time.monotonic()
        st=state()
        refresh=time.monotonic()-start
        actual=st["account"]["daily"]
        check("daily count",len(days)==len(actual)==verified["daily_valuations"])
        rec=[["date","cash_error","equity_error","realized_error","unrealized_error","gross_error","drawdown_error"]]
        for expected,row in zip(days,actual):
            expected.update(json.loads(expected["payload_json"]))
            rec.append([row["trading_date"]]+[row[k]-expected[k] for k in ("cash_usd","equity_usd","realized_pnl_usd","unrealized_pnl_usd","gross_exposure_usd","drawdown_usd")])
        check("daily values",all(all(x==0 for x in r[1:]) for r in rec[1:]) and verified["max_error_usd"]<=1e-6)
        save("financial_reconciliation.csv",rec)
        save("performance_metrics.csv",[["startup_seconds","browser_seconds","state_seconds","rss_mib"],[boot,load,refresh,st["ram"]]])
        check("shutdown",post("shutdown",st["token"])==200 and child.wait(timeout=15)==0)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        save("dashboard_validation.csv",[["case","status"]]+checks)
        print(checks)

if __name__=="__main__":
    with TemporaryDirectory() as tmp:exercise(Path(tmp),Path(sys.argv[1]))

"""Read-only operational snapshot for local consumers."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def snapshot(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)) as c:
        c.row_factory=sqlite3.Row
        c.execute("BEGIN")
        def rows(sql):
            return [dict(r) for r in c.execute(sql)]
        control=rows("SELECT * FROM runtime_control")[0]
        states={r["symbol"]:json.loads(r["state_json"])["state"]
                for r in c.execute("SELECT symbol,state_json FROM strategy_states")}
        days=rows("SELECT * FROM daily_equity ORDER BY trading_date")
        previous=100000.0
        for day in days:
            day.update(json.loads(day.pop("payload_json")))
            day["return"]=day["equity_usd"]/previous-1
            previous=day["equity_usd"]
        events=rows("SELECT * FROM runtime_events ORDER BY id")
        for e in events:
            e["body"]=json.loads(e["body"])
        def last(kind):
            return next((e for e in reversed(events) if e["kind"]==kind),None)
        signals=[]
        for raw, in c.execute("SELECT inputs_json FROM session_inputs ORDER BY bar"):
            for delta in json.loads(raw)["deltas"].values():
                signals.extend(delta[2])
        return dict(control=control, signals=signals, pending={s:st["pending_actions"] for s,st in states.items()
                    if st["pending_actions"]}, positions=rows("SELECT * FROM positions WHERE quantity!=0"),
                    completed=rows("SELECT * FROM parent_trades WHERE state='CLOSED'"),
                    account=json.loads(c.execute("SELECT value_json FROM account_config WHERE key='account_state'").fetchone()[0]),
                    daily=days, timing=[v for e in events if e["kind"]=="open" for v in e["body"]["timing"]]+[e["body"] for e in events if e["kind"]=="late_exit"],
                    missed=[v for e in events if e["kind"]=="open" for v in e["body"]["misses"]],
                    incidents=[e for e in events if e["kind"] in ("invalid_market","disconnected","discrepancy")],
                    reconciliation=last("reconciliation"), backup=last("backup"), heartbeat=events[-1] if events else None)

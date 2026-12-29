"""Persistent event consumer. Only a synthetic account can accept executable events."""
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import numpy as np

from . import Mode
from ..account import PortfolioAccount
from ..backup import backup
from ..database import transaction, utc_now, refresh_writer_lock
from ..history import JournalCoordinator, LastMarket
from ..indicators import efficiency_ratio_at, vol_at
from ..recovery import validate, seal, RecoveryRequired, check_quarantine

LAB = "runtime_lab"
INACTIVE = "runtime_inactive"


def encode(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def instant(ts):
    d = datetime.fromisoformat(ts)
    if d.tzinfo is None or d.utcoffset().total_seconds():
        raise ValueError("UTC timestamp required")
    return d


def usable(tick, decision, execution, scheduled):
    source, seen = map(instant, (tick["source"],tick["seen"]))
    return (decision <= seen <= execution and scheduled <= source <= seen and
            (execution-source).total_seconds() <= 300 and
            0 < tick["bid"] <= tick["ask"] < math.inf)


def warm(coord, seed, market):
    for sym, bars in seed.items():
        inst = coord.instruments[sym]
        for date, price, close, spread in bars:
            inst.dates.append(date)
            inst.open.append(price)
            inst.close.append(close)
            inst.spread.append(spread)
        prices = np.asarray(inst.close)
        inst.er = [efficiency_ratio_at(prices,i) for i in range(len(prices))]
        inst.vol = [vol_at(prices,i) for i in range(len(prices))]
        inst._max_seen_bar = inst.st.last_processed_completed_bar = len(bars)-1
        market.update(date, {sym:dict(bid=close,ask=close+spread)})


def initialize(path, seed, dataset, *, synthetic=False):
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    if not seed or any(len(b)<596 for b in seed.values()):
        raise ValueError("insufficient warm-up")
    if not synthetic:
        from scripts.run_backtest import POINTS
        if set(seed)!=set(POINTS) or dataset != encode(seed)[1]:
            raise ValueError("initialization dataset mismatch")
    run = LAB if synthetic else INACTIVE
    acct = PortfolioAccount.create(path, account_run_id=run,
        environment="SYNTHETIC_TEST" if synthetic else "PROSPECTIVE_PAPER",
        strategy_version="C_v1_frozen", research_protocol_version="PAPER_TRADING_PROTOCOL_V1")
    try:
        c = acct.conn
        with transaction(c):
            c.execute("CREATE TABLE runtime_seed(id INTEGER PRIMARY KEY, raw TEXT, checksum TEXT)")
            c.execute("CREATE TABLE runtime_open(id INTEGER PRIMARY KEY, raw TEXT, checksum TEXT)")
            c.execute("CREATE TABLE runtime_events(id INTEGER PRIMARY KEY, ts TEXT, kind TEXT, body TEXT)")
            c.execute("CREATE TABLE runtime_control(id INTEGER PRIMARY KEY, mode TEXT, paused INTEGER, start_utc TEXT)")
            c.execute("INSERT INTO runtime_control VALUES (1,?,0,NULL)", (Mode.DRY_RUN.value if synthetic else Mode.PAPER_INACTIVE.value,))
            c.execute("""CREATE TRIGGER immutable_start BEFORE UPDATE OF start_utc ON runtime_control
                         WHEN OLD.start_utc IS NOT NULL BEGIN SELECT RAISE(ABORT,'immutable start'); END""")
            c.execute("INSERT INTO runtime_seed VALUES (1,?,?)",
                      encode(dict(version=1, dataset=dataset, history=seed, max_age=300)))
            coord = JournalCoordinator(acct,sorted(seed))
            warm(coord,seed,LastMarket())
            coord.checkpoint(seed)
            seal(c)
    finally:
        acct.close()
    return validate(path,run)


class Runtime:
    def __init__(self, path, backup_root=None):
        self.path = Path(path)
        self.backup_root = backup_root
        self.acct = PortfolioAccount.open(self.path,account_run_id=LAB)
        self.c = self.acct.conn
        try:
            self.reconcile()
            check_quarantine(self.c,LAB)
            seed = json.loads(self.c.execute("SELECT raw FROM runtime_seed").fetchone()[0])["history"]
            self.coord = JournalCoordinator(self.acct,sorted(seed))
            self.market = LastMarket()
            warm(self.coord,seed,self.market)
            self.index = self.coord.restore_history(self.market)
            self.event("restart",dict(sessions=self.index))
        except Exception:
            self.acct.close()
            raise

    def event(self, kind, body):
        self.c.execute("INSERT INTO runtime_events(ts,kind,body) VALUES (?,?,?)",
                       (utc_now(),kind,encode(body)[0]))

    def reconcile(self):
        try:
            result = validate(self.path,LAB)
        except Exception as exc:
            with transaction(self.c):
                self.c.execute("UPDATE runtime_control SET mode='RECOVERY_REQUIRED',paused=1")
                self.event("discrepancy",str(exc))
            raise
        self.event("reconciliation",result["financial"])
        return result

    def control(self, command):
        with transaction(self.c):
            mode = self.c.execute("SELECT mode FROM runtime_control").fetchone()[0]
            if mode == "RECOVERY_REQUIRED":
                raise RecoveryRequired("operator reconciliation required")
            if command == "suspend":
                self.c.execute("UPDATE runtime_control SET mode='RECOVERY_REQUIRED',paused=1")
            elif command in ("pause","resume"):
                self.c.execute("UPDATE runtime_control SET paused=?", (command=="pause",))
            else:
                raise ValueError(command)
            self.event(command,{})

    def check(self):
        check_quarantine(self.c,LAB)
        mode,paused = self.c.execute("SELECT mode,paused FROM runtime_control").fetchone()
        if mode!="DRY_RUN" or self.acct.environment!="SYNTHETIC_TEST":
            raise RecoveryRequired("runtime suspended")
        return paused

    def close(self):
        try:
            self.event("shutdown",{})
        finally:
            self.acct.close()

    def opening(self, date, references, ticks, *, scheduled, decision, execution,
                offline=False, invalid_fx=()):
        paused = self.check()
        prior = self.c.execute("SELECT raw FROM runtime_open").fetchone()
        if prior or self.c.execute("SELECT 1 FROM session_inputs WHERE trading_date=?", (date,)).fetchone():
            if prior and json.loads(prior[0])["date"]!=date:
                raise RecoveryRequired("previous session not completed")
            return "duplicate"
        t0,td,te = map(instant,(scheduled,decision,execution))
        if not t0 <= td <= te or scheduled[:10]!=date or execution[:10]!=date:
            raise ValueError("invalid session timing")
        self.reconcile()
        if not references or not set(references)<=self.coord.instruments.keys():
            raise ValueError("unknown or empty session")
        coord = self.coord
        misses, opens, timings = [], {}, []
        with transaction(self.c):
            for sym, ref in references.items():
                inst = coord.instruments[sym]
                if inst.dates[-1] >= date:
                    raise ValueError("nonchronological event")
                bar = len(inst.close)
                quotes = sorted(ticks.get(sym,[]),key=lambda t:instant(t["seen"]))
                tick = next((t for t in quotes if usable(t,td,te,t0)),None)
                q = opens[sym] = dict(open=ref, bar=bar, ts_utc=execution, candidates=quotes)
                st = inst.st
                due = st.scheduled_exit_bar is not None and st.position_qty and bar>=st.scheduled_exit_bar
                if not tick or sym in invalid_fx:
                    self.event("invalid_market",dict(symbol=sym,date=date,fx=sym in invalid_fx))
                    reason = "missing_fx" if sym in invalid_fx else "no_valid_quote"
                    if due or st.pending_actions:
                        misses.append(dict(symbol=sym,reason=reason,exit_due=bool(due)))
                    if st.state=="PENDING_ENTRY":
                        st.pending_actions.clear()
                        st.state="FLAT"
                        st.current_parent_id=None
                        st.scheduled_exit_bar=None
                    elif st.state=="PENDING_FLIP":
                        st.state="REVERSAL"
                        st.pending_actions.clear()
                    else:
                        st.pending_actions=[a for a in st.pending_actions if a["action"]!="entry_after_exit"]
                    continue
                q.update(bid=tick["bid"],ask=tick["ask"],quote_ts_utc=tick["source"],seen=tick["seen"])
                out = coord.on_open(sym,q)
                if out.get("status") in ("rejected","duplicate"):
                    raise RecoveryRequired(str(out))
            accepted = []
            for a in coord.pending:
                if (paused or offline or invalid_fx) and (a.is_entry or a.is_flip_open):
                    misses.append(dict(symbol=a.symbol,reason="offline" if offline else "risk_paused",action=a.action))
                    if a.is_entry:
                        coord._consume_canonical_open(a)
                    continue
                if a.is_flip_close and (paused or offline or invalid_fx):
                    a.is_flip_close=False
                    a.is_exit=True
                    a.action="exit"
                    a.reason="missed_flip_exit"
                    a.local_order_id=f"P{a.parent_id}-X"
                if a.is_exit and offline:
                    misses.append(dict(symbol=a.symbol,reason="overdue_exit",action=a.action))
                accepted.append(a)
            coord.pending=accepted
            required = {a.symbol for a in accepted}|{s for s,p in self.acct.positions.items() if p.quantity}
            rates,sources,marks=self.market.decision(date,required)
            day=coord.session_inputs(opens=opens,market_marks=marks,fx_sources=sources)
            day.update(date=date,bar=self.index,scheduled=scheduled,decision=decision,execution=execution,
                       misses=misses,close_ts=date+"T23:59:59Z",timing=timings)
            for miss in misses:
                miss.update(scheduled=scheduled,detected=execution)
            for a in accepted:
                q=opens[a.symbol]
                ref=q["open"]
                origin=self.c.execute("SELECT inputs_json FROM session_inputs WHERE trading_date=?",
                                      (coord.instruments[a.symbol].dates[-1],)).fetchone()
                last=json.loads(origin[0]) if origin else {}
                confirm=last.get("confirmed",scheduled)
                signal=last.get("signal_observed",confirm)
                if not instant(confirm)<=instant(signal)<=td:
                    raise ValueError("signal not yet observed")
                if instant(confirm)>td:
                    raise ValueError("decision precedes signal")
                timings.append(dict(symbol=a.symbol,action=a.action,signal_observed=signal,
                    confirmed=confirm,scheduled=scheduled,decision=decision,first_quote=q["seen"],
                    executed=execution,latency_seconds=(te-t0).total_seconds(),reference=ref,
                    price=a.price,difference=a.price-ref,slippage=(a.price-ref)*(1 if a.side=="buy" else -1)))
            if accepted:
                results=coord.process_pending(ts_utc=execution,fx_quotes=rates,market_marks=marks,fx_sources=sources)
                if len(results)!=len(accepted) or any(r["status"]!="ok" for r in results):
                    raise RecoveryRequired(str(results))
            coord.checkpoint(coord.instruments)
            self.c.execute("INSERT INTO runtime_open VALUES (1,?,?)",encode(day))
            self.event("open",dict(date=date,misses=misses,timing=timings))
            seal(self.c)
        return "ok"

    def completed(self,date,closes,confirmed,signal_observed=None):
        self.check()
        row=self.c.execute("SELECT raw FROM runtime_open").fetchone()
        if not row:
            if self.c.execute("SELECT 1 FROM session_inputs WHERE trading_date=?",(date,)).fetchone():
                return "duplicate"
            raise RecoveryRequired("no opening boundary")
        day=json.loads(row[0])
        if date!=day["date"] or instant(confirmed)<=instant(day["execution"]) or set(closes)!=set(day["opens"]):
            raise ValueError("incomplete session")
        self.reconcile()
        signal_observed=signal_observed or confirmed
        if instant(signal_observed)<instant(confirmed) or instant(confirmed)<=instant(day["close_ts"]):
            raise ValueError("unconfirmed close")
        day.update(closes=closes,confirmed=confirmed,signal_observed=signal_observed)
        for s,q in closes.items():
            spread=q["ask"]-q["bid"]
            if spread<0 or not 0<q["low"]<=q["bid"]<=q["high"]:
                raise ValueError("invalid close")
            day["opens"][s].update(spread=spread,raw_spread=spread)
        with transaction(self.c):
            self.coord.complete(date,day)
            self.market.update(date,closes)
            self.coord.record_daily_valuation(date=date,ts_utc=day["close_ts"],
                marks=dict(self.market.last,_market=self.market.market),audit_inputs=day)
            self.c.execute("DELETE FROM runtime_open")
            refresh_writer_lock(self.c,account_run_id=LAB,owner=self.acct.owner)
            seal(self.c)
        self.index+=1
        result=self.reconcile()
        if self.backup_root:
            folder=backup(self.path,self.backup_root,LAB)
            self.event("backup",folder.name)
        return result

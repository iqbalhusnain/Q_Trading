"""Persistent event consumer. Prospective delivery requires a verified activation record."""
import hashlib
import json
import math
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


def expired_flip(state):
    return next((a["due_bar"] for a in state.pending_actions if a.get("expired")), None)


def liquidation(action):
    action.is_flip_close=False
    action.is_exit=True
    action.action="exit"
    action.reason="missed_flip_exit"
    action.local_order_id=f"P{action.parent_id}-X"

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
    def __init__(self, path, backup_root=None, *, prospective=False):
        self.run = INACTIVE if prospective else LAB
        self.path = Path(path)
        self.backup_root = backup_root
        self._failed = False
        self.acct = PortfolioAccount.open(self.path,account_run_id=self.run)
        self.c = self.acct.conn
        try:
            self.reconcile()
            check_quarantine(self.c,self.run)
            seed = json.loads(self.c.execute("SELECT raw FROM runtime_seed").fetchone()[0])["history"]
            self.coord = JournalCoordinator(self.acct,sorted(seed))
            self.market = LastMarket()
            warm(self.coord,seed,self.market)
            deferred = self.deferred()
            self.index = self.coord.restore_history(self.market,deferred)+len(deferred)
            self.event("restart",dict(sessions=self.index))
        except Exception:
            self.acct.close()
            raise

    def event(self, kind, body):
        self.c.execute("INSERT INTO runtime_events(ts,kind,body) VALUES (?,?,?)",
                       (utc_now(),kind,encode(body)[0]))

    def reconcile(self):
        try:
            result = validate(self.path,self.run)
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
        if self._failed:
            raise RecoveryRequired("reopen after failed session")
        check_quarantine(self.c,self.run)
        mode,paused = self.c.execute("SELECT mode,paused FROM runtime_control").fetchone()
        if (mode,self.acct.environment)!= (("PAPER_ACTIVE","PROSPECTIVE_PAPER") if self.run==INACTIVE else ("DRY_RUN","SYNTHETIC_TEST")):
            raise RecoveryRequired("runtime suspended")
        return paused

    def close(self):
        try:
            self.event("shutdown",{})
        finally:
            self.acct.close()

    def deferred(self):
        return [json.loads(row[0]) for row in self.c.execute(
            "SELECT raw FROM runtime_open WHERE id>1 ORDER BY id")]

    def origin(self,date,symbol):
        row=self.c.execute("SELECT inputs_json FROM session_inputs WHERE trading_date=?",(date,)).fetchone()
        day=json.loads(row[0]) if row else next((d for d in self.deferred() if d["date"]==date),{})
        when=day.get("local_confirmed",{}).get(symbol)
        return dict(day,confirmed=when,signal_observed=when) if when else day

    def advance_local(self,day,closes,when):
        """Freeze once before later fills. Publish valuations in calendar order."""
        self.check()
        self.reconcile()
        # An overdue liquidation can commit between the monitor's initial
        # read and rollover. Freeze the authoritative post-liquidation journal.
        key=day["bar"]+2 if "boundary" in day else 1
        row=self.c.execute("SELECT raw FROM runtime_open WHERE id=?",(key,)).fetchone()
        if not row or (current:=json.loads(row[0]))["date"]!=day["date"]:
            raise RecoveryRequired("stale rollover")
        day=current
        d=day["date"]
        if instant(when)<=max(instant(day["close_ts"]),instant((day.get("followups") or [day])[-1]["execution"])):
            raise ValueError("unconfirmed close")
        self._failed=True
        with transaction(self.c):
            if "boundary" not in day:
                self.acct.reload()
                day.update(boundary=dict(cash=self.acct.cash_usd,realized=self.acct.realized_pnl_usd,
                    positions={s:vars(p).copy() for s,p in self.acct.positions.items()}),
                    closes={},deltas={},local_confirmed={})
                self.c.execute("DELETE FROM runtime_open WHERE id=1")
                self.index+=1
            for s,q in closes.items():
                if s in day["closes"] or not 0<q["low"]<=q["bid"]<=q["high"] or not q["bid"]<=q["ask"]:
                    raise ValueError("invalid local close")
                spread=q["ask"]-q["bid"]
                day["opens"][s].update(spread=spread,raw_spread=spread)
                day["local_confirmed"][s]=when
            if closes:
                part=dict(opens=day["opens"],closes=closes)
                self.coord.complete(d,part)
                day["deltas"].update(part["deltas"])
                day["closes"].update(closes)
                self.market.update(d,closes)
            self.c.execute("INSERT OR REPLACE INTO runtime_open VALUES (?,?,?)",(day["bar"]+2,*encode(day)))
            published=False
            for old in self.deferred():
                if old["opens"].keys()!=old["closes"].keys():
                    break
                market=LastMarket()
                seed=json.loads(self.c.execute("SELECT raw FROM runtime_seed").fetchone()[0])
                for s,bars in seed["history"].items():
                    date,_,price,spread=bars[-1]
                    market.update(date,{s:dict(bid=price,ask=price+spread)})
                for date,raw in self.c.execute("SELECT trading_date,inputs_json FROM session_inputs ORDER BY bar"):
                    market.update(date,json.loads(raw)["closes"])
                market.update(old["date"],old["closes"])
                old.update(confirmed=when,signal_observed=when)
                self.acct.record_daily_valuation(date=old["date"],ts_utc=old["close_ts"],
                    marks=dict(market.last,_market=market.market),audit_inputs=old,boundary=old["boundary"])
                self.c.execute("DELETE FROM runtime_open WHERE id=?",(old["bar"]+2,))
                published=True
            refresh_writer_lock(self.c,account_run_id=self.run,owner=self.acct.owner)
            seal(self.c)
        self._failed=False
        self.reconcile()
        if published and self.backup_root:
            self.event("backup",backup(self.path,self.backup_root,self.run).name)

    def opening(self, date, references, ticks, *, scheduled, decision, execution,
                offline=False, invalid_fx=(), local_openings=None):
        paused = self.check()
        last_connection=self.c.execute("SELECT kind FROM runtime_events WHERE kind IN "
                                       "('disconnected','open') ORDER BY id DESC LIMIT 1").fetchone()
        offline=offline or bool(last_connection and last_connection[0]=="disconnected")
        prior = self.c.execute("SELECT raw FROM runtime_open WHERE id=1").fetchone()
        session=json.loads(prior[0]) if prior else None
        if session:
            if session["date"]!=date:
                raise RecoveryRequired("previous session not completed")
            overlap=set(references).intersection(session["opens"])
            if overlap:
                if overlap!=set(references) or any(session["opens"][s]["open"]!=references[s] for s in overlap):
                    raise RecoveryRequired("conflicting opening batch")
                return "duplicate"
            last=(session.get("followups") or [session])[-1]
            if instant(decision)<instant(last["execution"]) or instant(execution)<=instant(last["execution"]):
                raise ValueError("out of order opening batch")
        elif self.c.execute("SELECT 1 FROM session_inputs WHERE trading_date=?", (date,)).fetchone():
            return "duplicate"
        t0,td,te = map(instant,(scheduled,decision,execution))
        local_openings=local_openings or dict.fromkeys(references,scheduled)
        if (set(local_openings)!=set(references) or not references or
                any(v[:10]!=date for v in local_openings.values()) or
                max(map(instant,local_openings.values()))!=t0):
            raise ValueError("invalid instrument opening schedule")
        if self.run==INACTIVE:
            started=self.c.execute("SELECT start_utc FROM runtime_control").fetchone()[0]
            if not started or td<instant(started):
                raise ValueError("pre-activation decision")
        if not t0 <= td <= te or scheduled[:10]!=date or ((te-t0).total_seconds()>=86400 and not (offline and not ticks)):
            raise ValueError("invalid session timing")
        self.reconcile()
        if not references or not set(references)<=self.coord.instruments.keys():
            raise ValueError("unknown or empty session")
        coord = self.coord
        misses, opens, timings = [], {}, []
        self._failed = True
        with transaction(self.c):
            for sym, ref in references.items():
                inst = coord.instruments[sym]
                if inst.dates[-1] >= date:
                    raise ValueError("nonchronological event")
                bar = len(inst.close)
                quotes = sorted(ticks.get(sym,[]),key=lambda t:instant(t["seen"]))
                tick = next((t for t in quotes if usable(t,td,te,t0)),None)
                q = opens[sym] = dict(open=ref, bar=bar, ts_utc=execution, candidates=quotes,scheduled=local_openings[sym])
                st = inst.st
                due = st.scheduled_exit_bar is not None and st.position_qty and bar>=st.scheduled_exit_bar
                if not tick or sym in invalid_fx:
                    self.event("invalid_market",dict(symbol=sym,date=date,fx=sym in invalid_fx))
                    reason = "missing_fx" if sym in invalid_fx else "no_valid_quote"
                    if st.state=="PENDING_FLIP":
                        due=True
                        for pending in st.pending_actions:
                            pending["expired"]=True
                    if due or st.pending_actions:
                        misses.append(dict(symbol=sym,reason=reason,exit_due=bool(due)))
                    if st.state=="PENDING_ENTRY":
                        st.pending_actions.clear()
                        st.state="FLAT"
                        st.current_parent_id=None
                        st.scheduled_exit_bar=None
                    else:
                        st.pending_actions=[a for a in st.pending_actions if a["action"]!="entry_after_exit"]
                    continue
                q.update(bid=tick["bid"],ask=tick["ask"],quote_ts_utc=tick["source"],seen=tick["seen"])
                out = coord.on_open(sym,q)
                if out.get("status") in ("rejected","duplicate"):
                    raise RecoveryRequired(str(out))
            accepted = []
            for a in coord.pending:
                expired=expired_flip(coord.instruments[a.symbol].st) is not None
                if (paused or offline or invalid_fx or expired) and (a.is_entry or a.is_flip_open):
                    misses.append(dict(symbol=a.symbol,reason="offline" if offline else "risk_paused",action=a.action))
                    if a.is_entry:
                        coord._consume_canonical_open(a)
                    continue
                if a.is_flip_close and (paused or offline or invalid_fx or expired):
                    liquidation(a)
                if a.is_exit and offline:
                    misses.append(dict(symbol=a.symbol,reason="overdue_exit",action=a.action))
                accepted.append(a)
            coord.pending=accepted
            required = {a.symbol for a in accepted}|{s for s,p in self.acct.positions.items() if p.quantity}
            rates,sources,marks=self.market.decision(date,required)
            day=coord.session_inputs(opens=opens,market_marks=marks,fx_sources=sources)
            day.update(date=date,bar=self.index,scheduled=scheduled,decision=decision,execution=execution,
                       risk_block=bool(paused or offline or invalid_fx),offline=offline,
                       misses=misses,close_ts=date+"T23:59:59Z",timing=timings)
            for miss in misses:
                miss.update(scheduled=local_openings[miss["symbol"]],detected=execution)
            for a in accepted:
                q=opens[a.symbol]
                ref=q["open"]
                last=self.origin(coord.instruments[a.symbol].dates[-1],a.symbol)
                confirm=last.get("confirmed",scheduled)
                signal=last.get("signal_observed",confirm)
                if not instant(confirm)<=instant(signal)<=td:
                    raise ValueError("signal not yet observed")
                original_due=q["scheduled"]
                st=coord.instruments[a.symbol].st
                due_index=expired_flip(st) or st.scheduled_exit_bar
                if a.is_exit and due_index is not None and a.bar>due_index:
                    due_date=coord.instruments[a.symbol].dates[due_index]
                    original=self.origin(due_date,a.symbol)
                    original_due=original["opens"][a.symbol].get("scheduled",original["scheduled"])
                    ref=original["opens"][a.symbol]["open"]
                timings.append(dict(symbol=a.symbol,action=a.action,signal_observed=signal,
                    confirmed=confirm,scheduled=original_due,decision=decision,first_quote=q["seen"],
                    executed=execution,latency_seconds=(te-instant(original_due)).total_seconds(),reference=ref,
                    price=a.price,difference=a.price-ref,slippage=(a.price-ref)*(1 if a.side=="buy" else -1)))
            executed=timings
            if accepted:
                results=coord.process_pending(ts_utc=execution,fx_quotes=rates,market_marks=marks,fx_sources=sources)
                if len(results)!=len(accepted) or any(
                        r["status"]!="ok" and not (r["status"]=="rejected" and
                        r.get("reason")=="gross_exposure_cap" and r["action"]=="entry") for r in results):
                    raise RecoveryRequired(str(results))
                rejected={r["symbol"] for r in results if r["status"]=="rejected"}
                if rejected:
                    # The verifier needs all submitted intents to reconstruct capacity.
                    # The dashboard must count only successful simulated executions.
                    executed=[]
                    for timing in timings:
                        if timing["action"]=="entry" and timing["symbol"] in rejected:
                            misses.append(dict(symbol=timing["symbol"],action="entry",
                                               scheduled=timing["scheduled"],detected=execution,
                                               reason="gross_exposure_cap"))
                        else:
                            executed.append(timing)
            coord.checkpoint(coord.instruments)
            if session:
                # Keep a single union of local bars for the eventual valuation.
                # Economic inputs and execution times stay scoped to each batch.
                session.setdefault("initial_symbols",sorted(session["opens"]))
                session["opens"].update(day["opens"])
                session.setdefault("followups",[]).append(dict(day,kind="opening"))
                self.c.execute("UPDATE runtime_open SET raw=?,checksum=? WHERE id=1",encode(session))
            else:
                self.c.execute("INSERT INTO runtime_open VALUES (1,?,?)",encode(day))
            self.event("open",dict(date=date,misses=misses,timing=executed))
            seal(self.c)
        self._failed = False
        return "ok"

    def completed(self,date,closes,confirmed,signal_observed=None):
        self.check()
        row=self.c.execute("SELECT raw FROM runtime_open WHERE id=1").fetchone()
        if not row:
            if self.c.execute("SELECT 1 FROM session_inputs WHERE trading_date=?",(date,)).fetchone():
                return "duplicate"
            raise RecoveryRequired("no opening boundary")
        day=json.loads(row[0])
        if date!=day["date"] or instant(confirmed)<=instant((day.get("followups") or [day])[-1]["execution"]) or set(closes)!=set(day["opens"]):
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
        self._failed = True
        with transaction(self.c):
            self.coord.complete(date,day)
            self.market.update(date,closes)
            self.coord.record_daily_valuation(date=date,ts_utc=day["close_ts"],
                marks=dict(self.market.last,_market=self.market.market),audit_inputs=day)
            self.c.execute("DELETE FROM runtime_open WHERE id=1")
            refresh_writer_lock(self.c,account_run_id=self.run,owner=self.acct.owner)
            seal(self.c)
        self._failed = False
        self.index+=1
        result=self.reconcile()
        if self.backup_root:
            folder=backup(self.path,self.backup_root,self.run)
            self.event("backup",folder.name)
        return result

    def overdue_quote(self, symbol, tick, execution):
        """Retry a missed scheduled liquidation only. Never revive expired entries."""
        self.check()
        self.reconcile()
        row=self.c.execute("SELECT raw FROM runtime_open WHERE id=1").fetchone()
        if not row:
            return "no_session"
        day=json.loads(row[0])
        followups=day.setdefault("followups",[])
        origin=next((f for f in followups if f.get("kind")=="opening" and symbol in f["opens"]),day)
        if (not any(m["symbol"]==symbol and m.get("exit_due") for m in origin["misses"])
                or any(symbol in f["opens"] and f.get("kind")!="opening" for f in followups)):
            return "not_due"
        at=instant(execution)
        last=instant((followups or [day])[-1]["execution"])
        if ((at-instant(origin["scheduled"])).total_seconds()>=86400 or at<=last or instant(tick["seen"])<=last
                or not usable(tick,instant(origin["decision"]),at,instant(origin["scheduled"]))):
            self.event("invalid_market",dict(symbol=symbol,reason="overdue_quote"))
            return "invalid"
        coord=self.coord
        original=day["opens"][symbol]
        q=dict(original,bid=tick["bid"],ask=tick["ask"],quote_ts_utc=tick["source"],
               ts_utc=execution,seen=tick["seen"],candidates=[tick])
        self._failed=True
        with transaction(self.c):
            coord.on_open(symbol,q)
            if len(coord.pending)==2 and coord.pending[0].is_flip_close and coord.pending[1].is_flip_open:
                coord.pending.pop()
                liquidation(coord.pending[0])
            if len(coord.pending)!=1 or not coord.pending[0].is_exit:
                raise RecoveryRequired("expected one overdue exit")
            action=coord.pending[0]
            required={s for s,p in self.acct.positions.items() if p.quantity}
            rates,sources,marks=self.market.decision(day["date"],required)
            batch=coord.session_inputs(opens={symbol:q},market_marks=marks,fx_sources=sources)
            prior=self.origin(coord.instruments[symbol].dates[-1],symbol)
            ref=q["open"]
            scheduled=q.get("scheduled",origin["scheduled"])
            state=coord.instruments[symbol].st
            due=expired_flip(state) or state.scheduled_exit_bar
            if q["bar"]>due:
                old=self.origin(coord.instruments[symbol].dates[due],symbol)
                ref=old["opens"][symbol]["open"]
                scheduled=old["opens"][symbol].get("scheduled",old["scheduled"])
            diff=action.price-ref
            timing=dict(symbol=symbol,action="exit",signal_observed=prior["signal_observed"],
                        confirmed=prior["confirmed"],scheduled=scheduled,decision=origin["decision"],
                        first_quote=tick["seen"],executed=execution,latency_seconds=(at-instant(scheduled)).total_seconds(),
                        reference=ref,price=action.price,difference=diff,slippage=diff*(1 if action.side=="buy" else -1))
            batch.update(date=day["date"],decision=origin["decision"],execution=execution,scheduled=origin["scheduled"],
                         close_ts=day["close_ts"],misses=[],timing=[timing],risk_block=True)
            result,=coord.process_pending(ts_utc=execution,fx_quotes=rates,market_marks=marks,fx_sources=sources)
            if result["status"]!="ok":
                raise RecoveryRequired("overdue liquidation failed")
            followups.append(batch)
            self.c.execute("UPDATE runtime_open SET raw=?,checksum=? WHERE id=1",encode(day))
            self.event("late_exit",timing)
            seal(self.c)
        self._failed=False
        return "ok"

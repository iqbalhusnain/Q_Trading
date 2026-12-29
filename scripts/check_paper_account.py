"""Read-only, standard-library replay of audited Strategy C paper sessions."""
from __future__ import annotations

import argparse
from bisect import insort
import csv
import hashlib
import json
import math
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

TOL = 1e-6
LEGS = {"entry": "E", "exit": "X", "flip_close": "FC", "flip_open": "MO"}
RANK = {"exit": 0, "flip_close": 0, "flip_open": 1, "entry": 2}


class Unverifiable(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValueError(message)


def instant(value):
    dt = datetime.fromisoformat(value)
    require(dt.tzinfo is not None, f"ambiguous timestamp {value}")
    return dt.astimezone(timezone.utc)


def multiplier(symbol):
    return 100.0 if symbol == "XAUUSD" else 1.0


def fx(symbol, day):
    quote = symbol[3:]
    prices = day["fx_closes"]
    if quote == "USD":
        source, price, direction, rate = "USD", 1.0, "identity", 1.0
    elif "USD" + quote in prices:
        source = "USD" + quote
        price = prices[source]
        direction, rate = "inverse", 1 / price
    elif quote + "USD" in prices:
        source = quote + "USD"
        price = prices[source]
        direction, rate = "direct", price
    else:
        raise Unverifiable(f"missing FX source for {symbol}")
    date = day.get("observed", {}).get(source, day["close_ts"][:10])
    return rate, dict(source_symbol=source, source_price=price, direction=direction, source_date=date)


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


class Replay:
    def __init__(self, conn, run):
        self.conn, self.run = conn, run
        self.daily, self.fills = [], []
        self.local_dates = defaultdict(list)
        self.local_buffers = defaultdict(lambda: defaultdict(list))
        self.spreads = defaultdict(list)
        self.carries = self.fx_carries = 0
        self.max_error = 0.0
        self.active = {}  # symbol -> (parent, signed quantity, entry price)
        self.parents = {}
        self.pnl = defaultdict(float)
        self.last = {}
        self.signals = defaultdict(list)
        self.ordering = {}
        self.max_dd = self.realized = 0.0
        self.context = "database"

    def check(self, label, actual, expected):
        if isinstance(expected, dict):
            require(isinstance(actual, dict), f"{label}: expected object")
            for k, v in expected.items():
                require(k in actual, f"{label}.{k} missing")
                self.check(f"{label}.{k}", actual[k], v)
            require(actual.keys() == expected.keys(), f"{label}: unexpected {actual.keys() - expected.keys()}")
            return
        if type(expected) in (int, float):
            require(type(actual) in (int, float) and math.isfinite(actual) and math.isfinite(expected),
                    f"{label}: invalid number {actual!r}")
            error = abs(actual - expected)
            monetary = label.endswith(("_usd", ".cash_after", ".cash_before"))
            if monetary:
                self.max_error = max(self.max_error, error)
            if error <= (TOL if monetary else 1e-12):
                return
        elif actual == expected:
            return
        raise ValueError(f"{label}: expected {expected!r}, found {actual!r}")

    def load(self, table, *keys):
        result = {}
        for row in self.conn.execute(f"SELECT * FROM {table} WHERE account_run_id=? ORDER BY rowid",
                                     (self.run,)):
            key = tuple(row[k] for k in keys)
            require(key not in result, f"{table}: duplicate {key}")
            result[key] = dict(row)
        return result

    def match(self, table, key, **expected):
        row = self.tables[table].pop(key, None)
        label = f"{table}{key}"
        require(row is not None, f"{label}: missing record")
        for k, v in expected.items():
            value = row[k]
            if k.endswith("_json") and v is not None:
                try:
                    value = json.loads(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{label}.{k}: invalid JSON") from exc
            self.check(f"{label}.{k}", value, v)
        if table in ("fills", "cash_ledger"):
            require(row["id"] > self.ordering.get(table, 0), f"{table}.id out of sequence")
            self.ordering[table] = row["id"]
        return row

    def verify(self, *, checkpoint=False):
        self.checkpoint = checkpoint
        self.partial = None
        integrity = [r[0] for r in self.conn.execute("PRAGMA integrity_check")]
        require(integrity == ["ok"], f"SQLite integrity_check: {integrity}")
        violation = self.conn.execute("PRAGMA foreign_key_check").fetchone()
        require(not violation, f"foreign_key_check {tuple(violation) if violation else ''}")
        if not self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='session_inputs'").fetchone():
            raise Unverifiable("session_inputs unavailable: pre-v4 database")
        require(dict(self.conn.execute("SELECT key,value FROM db_metadata")).get("schema_version") == "4"
                and [r[0] for r in self.conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
                == [1, 2, 3, 4], "schema version mismatch")
        keys = dict(account_runs="", account_config="key", instruments="symbol", orders="order_id",
                    fills="fill_id", cash_ledger="fill_id", processed_events="event_identity",
                    positions="symbol", parent_trades="symbol parent_id", daily_equity="trading_date",
                    position_marks="symbol ts_utc", strategy_states="symbol",
                    accounting_incidents="event_identity", pending_actions="", signals="",
                    market_observations="", fx_observations="")
        self.tables = {t: self.load(t, *k.split()) for t, k in keys.items()}
        run = self.match("account_runs", (), initial_equity_usd=100000.0)
        self.runtime = self.run in ("runtime_lab","runtime_inactive")
        if self.runtime:
            require(run["environment"] == ("SYNTHETIC_TEST" if self.run=="runtime_lab" else "PROSPECTIVE_PAPER"),
                    "runtime environment")
            self.checkpoint = True
        self.historical = run["environment"] == "HISTORICAL_REPLAY" or self.runtime
        if self.historical:
            require(run["strategy_version"] == "C_v1_frozen" and
                    run["research_protocol_version"] == "PAPER_TRADING_PROTOCOL_V1",
                    "account_runs: incompatible historical strategy")
        self.cash = self.peak = run["initial_equity_usd"]
        require(run["environment"] == self.conn.execute(
            "SELECT value FROM db_metadata WHERE key='environment'").fetchone()[0],
            "account_runs.environment mismatch")
        sessions = self.load("session_inputs", "bar")
        if not sessions and not self.runtime:
            raise Unverifiable("session_inputs missing: cannot reconstruct quotes, intents or daily valuations")
        self.symbols = {k[0] for k in self.tables["instruments"]}
        require(self.symbols, "instruments empty")
        for sym in self.symbols:
            self.match("instruments", (sym,), active=1, contract_multiplier=multiplier(sym),
                       currency=None, quote_currency=None)
        self.last_confirmation={}
        self.overdue={}
        previous = self.runtime_seed() if self.runtime else None
        for bar in range(len(sessions)):
            self.context = f"session_inputs bar {bar}"
            require((bar,) in sessions, f"missing session_inputs bar {bar}")
            row = sessions[bar,]
            raw = row["inputs_json"]
            self.check("session_inputs.checksum", row["checksum"], hashlib.sha256(raw.encode()).hexdigest())
            day = json.loads(raw)
            extra = "deltas" if self.historical else "fx_closes"
            for name in ("close_ts", "opens", "closes", extra, "decision_marks", "fx_sources", "intents"):
                if name not in day:
                    raise Unverifiable(f"session_inputs bar {bar}: missing {name}")
            if self.runtime:
                self.runtime_batches(day,previous)
                self.check("runtime date",day["date"],row["trading_date"])
            if self.historical:
                self.historical_session(day, previous, bar, row["trading_date"])
            else:
                self.validate_session(day, previous, bar, row["trading_date"])
            if not self.runtime:
                self.execute(day, previous)
            self.mark(day)
            previous = day
        if self.runtime:
            for offset,(key,raw,checksum) in enumerate(self.conn.execute(
                    "SELECT id,raw,checksum FROM runtime_open ORDER BY id=1,id")):
                self.check("runtime_open checksum",hashlib.sha256(raw.encode()).hexdigest(),checksum)
                day=json.loads(raw)
                self.check("runtime_open bar",day["bar"],len(sessions)+offset)
                self.runtime_batches(day,previous)
                if key!=1:
                    self.check("deferred identity",key,day["bar"]+2)
                    require(set(day["closes"])<=set(day["opens"]),"unknown partial close")
                    if day["closes"]:
                        partial=dict(day,opens={s:day["opens"][s] for s in day["closes"]})
                        self.historical_session(partial,previous,day["bar"],day["date"])
                        previous=partial
        if checkpoint and self.historical and ("partial_flip",) in self.tables["account_config"]:
            self.context = "partial_flip"
            day = json.loads(self.match("account_config", ("partial_flip",))["value_json"])
            close, opening = day["intents"]
            require([close["action"], opening["action"]] == ["flip_close", "flip_open"]
                    and day["bar"] == len(sessions)
                    and all(close[k] == opening[k] for k in ("symbol", "parent_id", "bar", "side")),
                    "invalid partial_flip intents")
            self.partial = close["symbol"]
            require(close["bar"] == len(self.local_dates[self.partial]), "invalid partial_flip bar")
            day["fx_closes"] = previous["fx_closes"]
            self.decision(day, previous, day["close_ts"][:10])
            self.execute(dict(day, intents=[close]), previous)
        for key, incident in list(self.tables["accounting_incidents"].items()):
            if incident["category"] == "momentum_quarantine":
                require(incident["resolution_status"] == "resolved" or
                        (checkpoint and incident["resolution_status"] == "blocked"), "invalid quarantine")
                self.match("accounting_incidents", key)
        self.context = "final state"
        self.finish()
        for t, rows in self.tables.items():
            require(not rows, f"{t}: unexpected record {next(iter(rows), None)}")
        details = {}
        if self.historical:
            details = dict(carried_marks=self.carries, carried_fx_marks=self.fx_carries,
                           local_bars=sum(map(len, self.local_dates.values())),
                           flipped_parents=sum(p["flip_execution_bar"] is not None for p in self.parents.values()))
        return dict(**details, account_run_id=self.run, initial_equity_usd=run["initial_equity_usd"],
                    instruments=len(self.symbols), completed_parents=sum(p["state"] == "CLOSED"
                    for p in self.parents.values()), fills=len(self.fills), daily_valuations=len(self.daily),
                    position_marks=sum(d["n_positions"] for d in self.daily), open_positions=len(self.active),
                    ending_equity_usd=self.daily[-1]["expected_equity_usd"] if self.daily else self.cash,
                    max_daily_equity_error_usd=max((d["error_usd"] for d in self.daily),default=0),
                    max_error_usd=self.max_error, status="PASS")

    def runtime_batches(self,day,previous):
        """Replay the ordered financial commits before advancing any local bar."""
        initial=day.get("initial_symbols",list(day["opens"]))
        require(initial and len(set(initial))==len(initial),"invalid first batch")
        first=dict(day,opens={s:day["opens"][s] for s in initial})
        seen={}
        last=None
        for batch in [first,*day.get("followups",[])]:
            require(batch["date"]==day["date"] and
                    batch["close_ts"]==day["close_ts"],"batch session mismatch")
            symbols=set(batch["opens"])
            require(symbols and symbols<=self.symbols,"unknown opening symbol")
            if last is not None:
                require(instant(batch["execution"])>last,"nonchronological execution")
            if batch is first or batch.get("kind")=="opening":
                self.check("opening batch index",batch["bar"],day["bar"])
                require(not symbols.intersection(seen),"repeated instrument batch")
                if batch is not first:
                    require("initial_symbols" in day and instant(batch["decision"])>=last,
                            "nonchronological batch decision")
                for s,q in batch["opens"].items():
                    original=day["opens"][s]
                    for k,v in q.items():
                        self.check("opening batch "+s+"."+k,original[k],v)
                    require(set(original)-set(q)<= {"raw_spread","spread"},"batch quote fields")
                    seen[s]=batch
            else:
                a,=batch["intents"]
                s=a["symbol"]
                require(a["action"]=="exit" and s in self.overdue and symbols=={s} and s in seen and
                        batch["scheduled"]==seen[s]["scheduled"] and
                        last<instant(batch["timing"][0]["first_quote"]),"invalid overdue retry")
            self.runtime_timing(batch,previous)
            # Later confirmations can be present in the final ledger but
            # were unavailable when the earlier batch was sized.
            cutoff=instant(batch["decision"] if batch.get("kind")=="opening" or batch is first
                           else batch["execution"])
            available=dict(previous,closes={},observed={},fx_closes={})
            for sym,history in self.observations.items():
                when,date,quote=next(row for row in reversed(history) if row[0] is None or row[0]<=cutoff)
                available["closes"][sym]=quote
                available["observed"][sym]=date
                available["fx_closes"][sym]=quote["bid"]
            batch["fx_closes"]=available["fx_closes"]
            self.decision(batch,available,day["date"])
            self.execute(batch,available)
            last=instant(batch["execution"])
        require(set(seen)==set(day["opens"]),"missing instrument batch")
        if "boundary" in day:
            snap=day["boundary"]
            self.check("boundary cash",snap["cash"],self.cash)
            self.check("boundary realized",snap["realized"],self.realized)
            self.check("boundary positions",{s:(p["quantity"],p["avg_entry_price"],p["multiplier"])
                for s,p in snap["positions"].items() if p["quantity"]},
                {s:(q,p,multiplier(s)) for s,(_,q,p) in self.active.items()})
            require(day["local_confirmed"].keys()==day["closes"].keys(),"local confirmations")
            for ts in day["local_confirmed"].values():
                require(instant(ts)>max(last,instant(day["close_ts"])) and
                        instant(ts)<=instant(day.get("confirmed",ts)),"local confirmation order")
        if "confirmed" in day:
            require(instant(day["confirmed"])>last,"confirmation precedes execution")

    def runtime_seed(self):
        raw,checksum=self.conn.execute("SELECT raw,checksum FROM runtime_seed WHERE id=1").fetchone()
        self.check("runtime seed",hashlib.sha256(raw.encode()).hexdigest(),checksum)
        info=json.loads(raw)
        require(info["version"]==1 and info["max_age"]==300 and set(info["history"])==self.symbols,
                "runtime configuration")
        mode,paused,started=self.conn.execute("SELECT mode,paused,start_utc FROM runtime_control").fetchone()
        require(paused in (0,1),"pause state")
        if self.run=="runtime_lab":
            require(started is None and mode in ("DRY_RUN","RECOVERY_REQUIRED"),"activation locked")
        elif started is not None:
            events=list(self.conn.execute("SELECT ts,body FROM runtime_events WHERE kind='activation'"))
            require(len(events)==1 and events[0][0]==started and mode in ("PAPER_ACTIVE","RECOVERY_REQUIRED")
                    and json.loads(events[0][1])["dataset"]==self.conn.execute("SELECT checksum FROM runtime_seed").fetchone()[0],
                    "invalid activation")
            for raw, in self.conn.execute("SELECT raw FROM runtime_open UNION ALL SELECT inputs_json FROM session_inputs"):
                require(instant(json.loads(raw)["decision"])>=instant(started),"pre-activation decision")
        else:
            require(mode=="PAPER_INACTIVE","activation locked")
            require(not self.conn.execute("SELECT 1 FROM session_inputs UNION ALL SELECT 1 FROM runtime_open").fetchone(),
                    "inactive execution")
        day=dict(closes={},fx_closes={},observed={})
        for sym,bars in info["history"].items():
            dates=[r[0] for r in bars]
            require(len(dates)>=596 and dates==sorted(set(dates)),"warm-up dates")
            self.local_dates[sym].extend(dates)
            date,_,price,spread=bars[-1]
            day["closes"][sym]=dict(bid=price,ask=price+spread)
            day["observed"][sym]=date
            day["fx_closes"][sym]=price
        day["close_ts"]=max(day["observed"].values())+"T23:59:59Z"
        self.observations={s:[(None,day["observed"][s],q)] for s,q in day["closes"].items()}
        return day

    def runtime_timing(self,day,previous):
        start,decision,execution=[instant(day[k]) for k in ("scheduled","decision","execution")]
        require(start<=decision<=execution and day["scheduled"][:10]==day["date"] and (
                (execution-start).total_seconds()<86400 or
                (day.get("offline") and day["risk_block"] and not day["intents"] and
                 not any(q["candidates"] for q in day["opens"].values()))),
                "runtime clock order")
        require(len(day["timing"])==len(day["intents"]),"timing cardinality")
        for sym,q in day["opens"].items():
            opening=q.get("scheduled",day["scheduled"])
            require(opening[:10]==day["date"] and instant(opening)<=start,"invalid instrument schedule")
            self.check("local opening index",q["bar"],len(self.local_dates[sym]))
            require(day["date"]>self.local_dates[sym][-1],"repeated opening")
        for m in day["misses"]:
            if m.get("exit_due"):
                symbol=m["symbol"]
                require(symbol in self.active,"unowned overdue exit")
                self.overdue.setdefault(symbol,(day["opens"][symbol].get("scheduled",day["scheduled"]),day["opens"][symbol]["open"]))
        for a,t in zip(day["intents"],day["timing"]):
            require(not day["risk_block"] or a["action"]=="exit","forbidden risk increase")
            sym=a["symbol"]
            q=day["opens"][sym]
            eligible=[x for x in q["candidates"] if 0<x["bid"]<=x["ask"]<math.inf and
                      start<=instant(x["source"])<=instant(x["seen"])<=execution and
                      decision<=instant(x["seen"]) and (execution-instant(x["source"])).total_seconds()<=300]
            require(eligible,"no observable quote")
            tick=min(eligible,key=lambda x:instant(x["seen"]))
            for k in ("bid","ask","seen"):
                self.check("first executable "+k,q[k],tick[k])
            self.check("source timestamp",q["quote_ts_utc"],tick["source"])
            self.check("execution timestamp",q["ts_utc"],day["execution"])
            confirmation,signal=self.last_confirmation.get(sym,(day["scheduled"],day["scheduled"]))
            require(instant(confirmation)<=instant(signal)<=decision,"signal not yet known")
            price=tick["ask" if a["side"]=="buy" else "bid"]
            due,ref=q.get("scheduled",day["scheduled"]),q["open"]
            if a["action"]=="exit":
                due,ref=self.overdue.pop(sym,(due,ref))
            delta=price-ref
            self.check("runtime timing",t,dict(symbol=sym,action=a["action"],signal_observed=signal,
                confirmed=confirmation,scheduled=due,decision=day["decision"],
                first_quote=tick["seen"],executed=day["execution"],latency_seconds=(execution-instant(due)).total_seconds(),
                reference=ref,price=price,difference=delta,slippage=delta*(1 if a["side"]=="buy" else -1)))

    def historical_session(self, day, prev, bar, date):
        """Rebuild each latest observable price from the sparse session journal."""
        self.check("session_inputs.bar", day["bar"], bar)
        self.check("close_ts", day["close_ts"], date + "T23:59:59Z")
        symbols = set(day["opens"])
        require(symbols and symbols <= self.symbols and symbols == set(day["closes"]) == set(day["deltas"]),
                "session_inputs: inconsistent local calendars")
        if prev:
            require(prev["close_ts"][:10] < date, "session_inputs: unordered dates")
        closes = dict(prev["closes"]) if prev else {}
        observed = dict(prev["observed"]) if prev else {}
        for sym, q in day["opens"].items():
            self.check(f"{sym}.bar", q["bar"], len(self.local_dates[sym]))
            self.local_dates[sym].append(date)
            buffers = self.local_buffers[sym]
            er, vol, signals, transitions = day["deltas"][sym]
            for name, value in (("open", q["open"] if self.runtime else q["bid"]), ("close", day["closes"][sym]["bid"]),
                                ("spread", q["spread"]), ("er", er), ("vol", vol)):
                buffers[name].append(value)
            buffers["signals"].extend(signals)
            buffers["transition_history"].extend(transitions)
            if self.runtime:
                local=day.get("local_confirmed",{}).get(sym)
                confirmed=local or day["confirmed"]
                signal=local or day["signal_observed"]
                require(instant(signal)>=instant(confirmed)>instant(day["close_ts"]),"runtime confirmation")
                self.last_confirmation[sym]=confirmed,signal
                self.observations[sym].append((instant(confirmed),date,
                    {k:day["closes"][sym][k] for k in ("bid","ask")}))
                price=day["closes"][sym]
                require(0<price["bid"]<=price["ask"], "runtime close")
                self.check("closing spread",price["ask"]-price["bid"],q["spread"])
                closes[sym]={k:price[k] for k in ("bid","ask")}
                observed[sym]=date
                continue
            self.check(f"{sym}.ts_utc", q["ts_utc"], date + "T00:00:00Z")
            self.check(f"{sym}.quote_ts_utc", q["quote_ts_utc"], q["ts_utc"])
            require(instant(q["ts_utc"]) < instant(day["close_ts"]), "quote timestamp causality")
            history = self.spreads[sym]
            raw = q["raw_spread"]
            if raw is not None and raw > 0:
                insort(history, raw)
                spread = raw
            elif history:
                n = len(history)
                spread = (history[n // 2] + history[(n - 1) // 2]) / 2
            else:
                spread = 0.0
            self.check(f"{sym}.spread", q["spread"], spread)
            self.check(f"{sym}.open", q["bid"], q["open"])
            for pair in (q, day["closes"][sym]):
                require(pair["bid"] > 0, f"{sym} invalid bid")
                self.check(f"{sym}.ask", pair["ask"], pair["bid"] + spread)
            closes[sym] = {k: day["closes"][sym][k] for k in ("bid", "ask")}
            observed[sym] = date
        day.update(observed=observed, closes=closes, fx_closes={s: q["bid"] for s, q in closes.items()})
        if not self.runtime:
            self.decision(day, prev, date)

    def decision(self, day, prev, date):
        # Only the prior snapshot can fund an allocation. USD identity is timeless.
        required = set(self.active) | {a["symbol"] for a in day["intents"]}
        marks, sources = {}, {}
        for sym in required:
            if not prev or sym not in prev["closes"]:
                raise Unverifiable(f"{date} missing decision mark for {sym}")
            rate, src = fx(sym, prev if sym[3:] != "USD" else day)
            if sym[3:] != "USD":
                require(src["source_date"] < date, f"{sym} noncausal decision FX")
            sources[sym] = src
            marks[sym] = dict(prev["closes"][sym], quote_to_usd_rate=rate, fx_source=src,
                              instrument_obs_ts=prev["observed"][sym] + "T23:59:59Z")
        self.check("decision_marks", day["decision_marks"], marks)
        self.check("fx_sources", day["fx_sources"], sources)

    def validate_session(self, day, prev, bar, date):
        self.check("bar", day["bar"], bar)
        self.check("close_ts", day["close_ts"], date + "T23:59:59Z")
        close = instant(day["close_ts"])
        if prev:
            require(instant(prev["close_ts"]) < close, "non-increasing session dates")
        for name in ("opens", "closes"):
            require(set(day[name]) == self.symbols, f"{name}: instruments mismatch")
            for s, q in day[name].items():
                require(0 < q["bid"] <= q["ask"] and math.isfinite(q["ask"]), f"{s} invalid {name} bid/ask")
        for src, price in day["fx_closes"].items():
            require(0 < price and math.isfinite(price), f"invalid FX price {src}")
        marks, sources = {}, {}
        for s, q in day["opens"].items():
            event = instant(q["ts_utc"])
            self.check(f"{s}.bar", q["bar"], bar)
            require(event.date().isoformat() == date and instant(q["quote_ts_utc"]) <= event < close,
                    f"{s} quote timestamp causality")
            if prev:
                require(instant(prev["close_ts"]) < event, f"{s} future decision mark")
                rate, source = fx(s, prev)
                marks[s] = dict(prev["closes"][s], mark_ts=prev["close_ts"],
                                quote_to_usd_rate=rate, fx_source=source)
                if s[3:] != "USD":
                    sources[s] = source
        self.check("decision_marks", day["decision_marks"], marks)
        if prev:
            self.check("fx_sources", day["fx_sources"], sources)
        elif day["intents"]:
            raise Unverifiable("missing prior session for opening allocation")

    def values(self, day, execution=None):
        values = {}
        for s, (_, qty, avg) in self.active.items():
            quote = execution[1] if execution and s == execution[0] else day["closes"][s]
            mark = quote["bid" if qty > 0 else "ask"]
            rate, source = fx(s, day)
            net = qty * mark * multiplier(s) * rate
            pnl = qty * (mark - avg) * multiplier(s) * rate
            values[s] = (mark, rate, source, net, pnl)
        return values

    def execute(self, day, prev):
        equity = None
        ranks = dict(RANK, entry=1) if self.historical else RANK
        intents = sorted(day["intents"], key=lambda a: (ranks[a["action"]], a["symbol"]))
        for a in intents:
            s, pid, leg, side = (a[k] for k in ("symbol", "parent_id", "action", "side"))
            bar = day["opens"][s]["bar"]
            self.context = f"bar {bar} {s} P{pid} {leg}"
            self.check("intent.bar", a["bar"], bar)
            require(side in ("buy", "sell") and pid > 0, "invalid side or parent")
            if leg in ("entry", "flip_close"):
                disposition = "flip" if leg == "flip_close" else "entered"
                parent = pid
                if a["reason"] == "fresh_signal_after_scheduled_exit":
                    # The expiring parent's signal is reused at the shared open.
                    parent = pid - 1
                    disposition = ("blocked_momentum_expiring" if self.parents[s, parent]["momentum_qty"]
                                   else "blocked_expiring")
                direction = 1 if side == "sell" else -1
                if leg == "flip_close":
                    direction = -direction
                self.signals[s].append((bar - 1, parent, direction, disposition))
            key = s, pid
            local = f"P{pid}-{LEGS[leg]}"
            oid = f"{s}|{local}"
            q = day["opens"][s]
            ts = instant(q["ts_utc"]).isoformat()
            px = q["ask" if side == "buy" else "bid"]
            rate, source = fx(s, prev if s[3:] != "USD" else day)
            mult = multiplier(s)
            sign = 1 if side == "buy" else -1
            realized = 0.0
            if leg in ("exit", "flip_close"):
                require(s in self.active and self.active[s][0] == pid, "parent missing or mismatched")
                _, old, avg = self.active.pop(s)
                require(old * sign < 0, "liquidation side")
                qty = -old
                realized = old * (px - avg) * mult * rate
                p = self.parents[key]
                p["total_return_usd"] += realized
                due = p["entry_bar"] + 20
                if leg == "flip_close":
                    require(p["flip_execution_bar"] is None and p["entry_bar"] < bar < due, "invalid flip timing")
                    p.update(flip_execution_bar=bar, realized_reversal_pnl_usd=realized)
                else:
                    if self.runtime:
                        require(bar >= due or a["reason"] == "missed_flip_exit","premature runtime exit")
                    else:
                        self.check("scheduled_exit_bar", bar, due)
                    if p["flip_execution_bar"] is not None:
                        p["momentum_pnl_usd"] = realized
                    p.update(state="CLOSED", final_status="CLOSED", exit_bar=bar, final_exit_bar=bar,
                             closed_at_utc=ts, final_exit_ts_utc=ts)
            else:
                require(s not in self.active, "overlapping parent")
                if equity is None:
                    values = self.values(prev)
                    equity = self.cash + sum(x[4] for x in values.values())
                    capacity = max(0.0, equity - sum(abs(x[3]) for x in values.values()))
                if leg == "entry":
                    require(key not in self.parents, "duplicate parent")
                    requested = equity * (1 / 28) if self.historical else equity / 28
                else:
                    p = self.parents[key]
                    require(p["flip_execution_bar"] == bar and p["momentum_qty"] is None and
                            (p["side"] == "long") == (sign < 0), "invalid momentum handover")
                    requested = p["original_allocated_usd"] + p["realized_reversal_pnl_usd"]
                target = min(capacity, requested)
                if target <= 1e-9:
                    self.match("accounting_incidents", (f"coord|{oid}|{bar}",), symbol=s, order_id=oid,
                               fill_id=None, category="gross_exposure_cap", resolution_status="rejected",
                               expected_json={"target_usd": requested},
                               received_json={"remaining_gross_capacity": capacity})
                    continue
                qty = sign * target / (px * mult * rate)
                capacity = max(0.0, capacity - abs(qty) * px * mult * rate)
                self.active[s] = pid, qty, px
                if self.historical:
                    capacity = max(0.0, equity - sum(abs(x[3]) for x in self.values(prev).values()))
                if leg == "entry":
                    direction = "long" if qty > 0 else "short"
                    self.parents[key] = dict(state="OPEN", final_status="OPEN", entry_bar=bar,
                        original_entry_bar=bar, side=direction, original_direction=direction,
                        original_allocated_usd=target, local_parent_id=pid, opened_at_utc=ts,
                        original_entry_ts_utc=ts, total_return_usd=0.0, total_fees_usd=0.0,
                        exit_bar=None, closed_at_utc=None, final_exit_bar=None, final_exit_ts_utc=None,
                        original_scheduled_exit_bar=None, signal_bar=None, flip_decision_bar=None,
                        flip_execution_bar=None, momentum_entry_bar=None, momentum_qty=None,
                        realized_reversal_pnl_usd=None, momentum_pnl_usd=None)
                else:
                    p.update(momentum_entry_bar=bar, momentum_qty=abs(qty))
            before = self.cash
            self.cash += realized
            self.realized += realized
            self.pnl[s] += realized
            self.last[s] = bar, px, rate
            unreal = sum(x[4] for x in self.values(prev, (s, q)).values())
            self.confirm(a, oid, local, ts, px, qty, source, rate, realized, before, unreal)
        for s, (pid, _, _) in self.active.items():
            bar = len(self.local_dates[s]) - 1 if self.historical else day["bar"]
            if self.runtime and (s not in day["opens"] or any(
                    m["symbol"]==s and m.get("exit_due") for m in day["misses"])):
                continue
            if self.runtime:
                bar=day["opens"][s]["bar"]
            require(bar < self.parents[s, pid]["entry_bar"] + 20, f"{s} overdue parent")
        for a in intents:
            if a["action"] == "flip_close":
                p = self.parents[a["symbol"], a["parent_id"]]
                require(self.partial == a["symbol"] or p["momentum_entry_bar"] == a["bar"], "missing momentum leg")


    def confirm(self, a, oid, local, ts, px, qty, source, rate, realized, before, unreal):
        s, pid, bar = a["symbol"], a["parent_id"], a["bar"]
        fid = f"F|{oid}|{bar}"
        event = f"E|{oid}|{fid}"
        self.match("orders", (oid,), symbol=s, parent_id=pid, bar=bar, side=a["side"], qty=abs(qty),
                   action=a["action"], status="CONFIRMED", confirmed_fill_id=fid, payload_json=None,
                   local_order_id=None, local_parent_id=None, leg=None, execution_ts_utc=None,
                   quote_to_usd_rate=None, fx_source_json=None)
        auth = dict(account_run_id=self.run, order_id=oid, fill_id=fid, symbol=s, parent_id=pid,
                    bar=bar, execution_ts_utc=ts, side=a["side"], qty=qty, price=px,
                    multiplier=multiplier(s), quote_to_usd_rate=rate, fees_usd=0.0,
                    fx_direction=source["direction"], fx_source_ts=source["source_date"],
                    fx_source_price=source["source_price"], fx_source_symbol=source["source_symbol"])
        meta = dict(leg=a["action"], reason=a["reason"], local_parent_id=pid, equity_status="complete",
                    unrealized_usd_after=unreal)
        equity = self.cash + unreal
        row = self.match("fills", (fid,), **auth, event_identity=event, local_order_id=local,
                         fx_source_json=source, realized_pnl_usd=realized, cash_after_usd=self.cash,
                         equity_after_usd=equity, payload_json=dict(authoritative=auth, meta=meta))
        self.match("processed_events", (event,), event_type="fill_applied", symbol=s,
                   payload_json=dict(bar=bar, order_id=oid, fill_id=fid))
        self.match("cash_ledger", (fid,), entry_type="fill_realized_pnl", symbol=s, order_id=oid,
                   ts_utc=ts, event_identity=event, fees_usd=0.0, amount_usd=realized,
                   realized_pnl_usd=realized, balance_after_usd=self.cash,
                   payload_json=dict(cash_before=before, cash_after=self.cash, price=px, qty=qty,
                                     side=a["side"], reason=a["reason"], fx_source=source, quote_to_usd_rate=rate))
        self.fills.append(dict(fill_id=fid, execution_ts_utc=ts, leg=a["action"], expected_qty=qty,
                               actual_qty=row["qty"], expected_price=px, actual_price=row["price"],
                               fx_rate=rate, realized_usd=realized, expected_cash_usd=self.cash,
                               actual_cash_usd=row["cash_after_usd"], expected_equity_usd=equity,
                               actual_equity_usd=row["equity_after_usd"],
                               error_usd=abs(equity - row["equity_after_usd"])))

    def mark(self, day):
        ts = day["close_ts"]
        date = ts[:10]
        self.context = date
        gross = net = unreal = 0.0
        for s, (mark, rate, source, exposure, pnl) in self.values(day).items():
            _, qty, avg = self.active[s]
            quote = day["closes"][s]
            obs = day["observed"][s] + "T23:59:59Z" if self.historical else ts
            self.carries += obs != ts
            self.fx_carries += source["source_date"] != date
            gross += abs(exposure)
            net += exposure
            unreal += pnl
            details = dict(**quote, symbol=s, mark=mark, qty=qty, avg_entry_price=avg,
                           multiplier=multiplier(s), gross_usd=abs(exposure), net_usd=exposure,
                           unrealized_usd=pnl, quote_to_usd_rate=rate,
                           fx=dict(**source, mode="mark", observation_ts=None, carried=False,
                                   rate=rate, symbol=s, quote=s[3:]))
            self.match("position_marks", (s, ts), **quote, symbol_bid=quote["bid"], symbol_ask=quote["ask"],
                       mark_price=mark, liquidation_mark=mark, unrealized_pnl_usd=pnl,
                       position_quantity=qty, avg_entry_price=avg, multiplier=multiplier(s),
                       quote_currency=s[3:], quote_to_usd_rate=rate, fx_source_symbol=source["source_symbol"],
                       fx_source_price=source["source_price"], fx_source_ts=source["source_date"], instrument_obs_ts=obs,
                       valuation_ts_utc=ts, valuation_purpose="daily_mark", payload_json=details)
        equity = self.cash + unreal
        self.peak = max(self.peak, equity)
        dd = self.peak - equity
        self.max_dd = max(self.max_dd, dd)
        data = dict(drawdown_usd=dd, peak_equity_usd=self.peak, max_drawdown_usd=self.max_dd,
                    gross_exposure_usd=gross, net_exposure_usd=net, n_positions=len(self.active))
        actual = self.match("daily_equity", (date,), cash_usd=self.cash, equity_usd=equity,
                            realized_pnl_usd=self.realized, unrealized_pnl_usd=unreal, created_at_utc=ts,
                            payload_json=dict(**data, event_identity=None, valuation_purpose="daily_mark"))
        self.daily.append(dict(trading_date=date, cash_usd=self.cash, unrealized_usd=unreal,
                               expected_equity_usd=equity, actual_equity_usd=actual["equity_usd"],
                               error_usd=abs(equity - actual["equity_usd"]), **data))

    def finish(self):
        for key, p in self.parents.items():
            payload = {k: v for k, v in p.items() if k not in {
                "entry_bar", "exit_bar", "side", "original_entry_bar", "original_entry_ts_utc",
                "opened_at_utc", "closed_at_utc", "state", "final_status"}}
            payload.update(initial_allocated_usd=p["original_allocated_usd"], fees_usd=0.0,
                           realized_usd=p["total_return_usd"])
            self.match("parent_trades", key, **p, payload_json=payload)
        for s in self.symbols:
            pid, qty, avg = self.active.get(s, (None, 0.0, 0.0))
            side = ("long" if qty > 0 else "short") if qty else None
            dates = self.local_dates[s] if self.historical else [d["trading_date"] for d in self.daily]
            bar = len(dates) - 1
            if self.checkpoint and bar < 0 and (s,) not in self.tables["strategy_states"]:
                continue
            row = self.match("strategy_states", (s,), bar_index=bar)
            saved = json.loads(row["state_json"])
            if self.checkpoint and saved.get("journal") and self.historical:
                st = saved["state"]
                for k, v in dict(symbol=s, position_qty=qty, position_side=side,
                                 last_processed_completed_bar=bar).items():
                    self.check(f"strategy_states.{s}.{k}", st[k], v)
                if s in self.last:
                    last_bar, price, rate = self.last[s]
                    self.match("positions", (s,), quantity=qty, avg_entry_price=avg, side=side,
                               multiplier=multiplier(s), fees_usd=0.0, realized_pnl_usd=self.pnl[s],
                               payload_json=dict(last_quote_to_usd_rate=rate))
                    self.check("last_fill_bar", st["last_fill_bar"], last_bar)
                    self.check("last_fill_price", st["last_fill_price"], price)
                if qty:
                    self.check("current_parent_id", st["current_parent_id"], pid)
                    self.check("scheduled_exit_bar", st["scheduled_exit_bar"], self.parents[s,pid]["entry_bar"] + 20)
                    require(st["state"] in ("REVERSAL", "MOMENTUM", "PENDING_FLIP"), "invalid active state")
                elif self.partial == s:
                    require(st["state"] == "PENDING_FLIP" and any(
                        a["action"] == "flip_open_pending" and a["due_bar"] == bar+1
                        for a in st["pending_actions"]), "missing flip continuation")
                else:
                    require(st["state"] in ("FLAT", "PENDING_ENTRY"), "invalid flat state")
                continue
            if saved.get("journal"):
                raise Unverifiable("unfinished historical replay: compact checkpoint only")
            st = saved["state"]
            self.check("strategy_states.account_run_id", saved["account_run_id"], self.run)
            ids = [f"{s}|bar_close|{i}|0" for i in range(bar + 1)]
            if self.historical:
                while len(ids) > 5000:
                    ids = ids[3001:]
                require(saved["buffers"]["dates"] == dates, f"strategy_states.{s}.dates mismatch")
                for name, series in self.local_buffers[s].items():
                    if name == "signals":
                        actual = saved["outputs"][name]
                    elif name == "transition_history":
                        actual = st[name]
                    else:
                        actual = saved["buffers"][name]
                        if name in ("er", "vol"):
                            actual = [None if math.isnan(x) else x for x in actual]
                    require(actual == series, f"strategy_states.{s}.{name} disagrees with session journal")
            require(st["processed_event_ids"] == ids, f"strategy_states.{s}.processed_event_ids mismatch")
            signals = saved["outputs"]["signals"]
            for i, parent, direction, disposition in self.signals[s]:
                matches = [x for x in signals if x["signal_bar"] == i and x["symbol"] == s
                           and x["signal_date"] == dates[i]
                           and x["parent"] == parent and x["sign"] == direction
                           and x["disposition"] == disposition and x["regime_ok"]]
                require(len(matches) == 1, f"strategy_states.{s} missing or duplicate {disposition} signal at {i}")
            for signal in signals:
                if signal["disposition"] in ("entered", "flip") and signal["signal_bar"] < bar:
                    require((signal["signal_bar"], signal["parent"], signal["sign"], signal["disposition"])
                            in self.signals[s], f"strategy_states.{s} missing intent at {signal['signal_bar']}")
            expected = dict(symbol=s, position_qty=qty, position_side=side, current_parent_id=pid,
                            last_processed_completed_bar=bar, actual_entry_price=avg if qty else None)
            expected["last_processed_event_id"] = ids[-1]
            entries = [(pid, p) for (sym, pid), p in self.parents.items() if sym == s]
            if entries:
                _, latest = entries[-1]
                expected.update(original_signal_bar=latest["entry_bar"] - 1,
                                original_signal_direction=1 if latest["side"] == "short" else -1,
                                original_signal_timestamp=latest["opened_at_utc"])
            if s in self.last:
                last_bar, price, rate = self.last[s]
                self.match("positions", (s,), quantity=qty, avg_entry_price=avg, side=side,
                           multiplier=multiplier(s), fees_usd=0.0, realized_pnl_usd=self.pnl[s],
                           payload_json=dict(last_quote_to_usd_rate=rate))
                expected.update(last_fill_bar=last_bar, last_fill_price=price)
            if qty:
                p = self.parents[s, pid]
                expected.update(scheduled_exit_bar=p["entry_bar"] + 20,
                                state="MOMENTUM" if p["momentum_qty"] else "REVERSAL")
            else:
                expected.update(state="FLAT", scheduled_exit_bar=None, pending_actions=[])
            for k, v in expected.items():
                self.check(f"strategy_states.{s}.{k}", st[k], v)
        self.match("account_config", ("account_state",), value_json=dict(
            cash_usd=self.cash, initial_equity_usd=100000.0, n_instruments=28, realized_pnl_usd=self.realized,
            fees_usd=0.0, peak_equity_usd=self.peak, max_drawdown_usd=self.max_dd))


def verify(path, run="run1", output=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        replay = Replay(conn, run)
        try:
            result = replay.verify()
        except Unverifiable:
            raise
        except (ValueError, TypeError, KeyError, sqlite3.Error, ArithmeticError, IndexError) as exc:
            raise ValueError(f"{replay.context}: {exc}") from exc
        if output:
            output.mkdir(parents=True, exist_ok=True)
            write_csv(output / "daily_reconciliation.csv", replay.daily)
            write_csv(output / "fill_reconciliation.csv", replay.fills)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--account-run-id", default="run1")
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        result = verify(args.db, args.account_run_id, args.output_dir)
    except (ValueError, sqlite3.Error, OSError) as exc:
        result = dict(status="UNVERIFIABLE" if isinstance(exc, Unverifiable) else "FAIL", diagnostic=str(exc))
    report = json.dumps(result, indent=2, allow_nan=False)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "verification_summary.json").write_text(report + "\n", encoding="utf-8")
    print(report)
    return {"PASS": 0, "FAIL": 1, "UNVERIFIABLE": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())

"""Replay raw local D1 histories. No reference ledgers are read by this program."""
import argparse
import csv
from contextlib import ExitStack
import gc
import json
from pathlib import Path
import sys
import time

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "scripts")]
from qtrading.paper.account import PortfolioAccount
from qtrading.paper.database import transaction, refresh_writer_lock, release_writer_lock
from qtrading.paper.recovery import writer, validate, claim, seal
from qtrading.paper.history import Calendar, HistoricalCoordinator, LastMarket

RUN = "history_c"
CHECKS = {"pending_entry", "active_reversal", "pending_flip", "between_flip_legs",
          "active_momentum", "shared_open", "multiple_positions", "missing_session", "no_fill"}


def connect(db, symbols, owner, hook, stack, existing=True):
    if existing:
        account = PortfolioAccount._open(db, account_run_id=RUN)
    else:
        account = PortfolioAccount._create(db, environment="HISTORICAL_REPLAY", account_run_id=RUN,
            strategy_version="C_v1_frozen", research_protocol_version="PAPER_TRADING_PROTOCOL_V1")
    stack.callback(account.conn.close)
    from qtrading.paper.recovery import check_quarantine
    check_quarantine(account.conn, RUN)
    claim(account.conn, RUN, owner)
    account._fault_hook = hook
    if hook:
        account.conn.before_insert = lambda: hook("before_fill")
    coord = HistoricalCoordinator(account, symbols)
    market = LastMarket()
    count = coord.restore_history(market)
    return coord, market, count


def stage(coord, market, date, quotes):
    for sym, q in quotes.items():
        output = coord.on_open(sym, q)
        if output.get("status") in ("duplicate", "rejected"):
            raise ValueError((date, sym, output))
    required = {a.symbol for a in coord.pending}
    required.update(s for s, p in coord.account.positions.items() if p.quantity)
    rates, sources, marks = market.decision(date, required)
    return dict(ts_utc=date + "T00:00:00Z", fx_quotes=rates, market_marks=marks, fx_sources=sources)


def execute(coord, context):
    expected = len(coord.pending)
    if not expected:
        return
    results = coord.process_pending(**context)
    if len(results) != expected or any(r["status"] != "ok" for r in results):
        raise ValueError((context["ts_utc"], results))


def restart_reasons(coord, audit, universe):
    states = [inst.st for inst in coord.instruments.values()]
    reasons = set()
    for name, label in (("PENDING_ENTRY", "pending_entry"), ("PENDING_FLIP", "pending_flip"),
                        ("REVERSAL", "active_reversal"), ("MOMENTUM", "active_momentum")):
        if any(st.state == name for st in states):
            reasons.add(label)
    if any(a["action"] == "entry_after_exit" for st in states for a in st.pending_actions):
        reasons.add("shared_open")
    if sum(bool(p.quantity) for p in coord.account.positions.values()) > 1:
        reasons.add("multiple_positions")
    if not audit["intents"]:
        reasons.add("no_fill")
    if any(s not in audit["opens"] and coord.instruments[s].close for s in universe):
        reasons.add("missing_session")
    return reasons


def replay(calendar, db, restart=False, resume=False, stop=None, hook=None):
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.suffix.lower() == ".json":
        raise ValueError("database path conflicts with progress JSON")
    with writer(db) as owner, ExitStack() as stack:
        if resume:
            validate(db, RUN, calendar)
        return _run(calendar, db, restart, resume, stop, owner, hook, stack)


def _run(calendar, db, restart, resume, stop, owner, hook, stack):
    if db.exists() and not resume:
        raise FileExistsError(f"Choose a fresh path or --resume: {db}")
    started = time.perf_counter()
    db.parent.mkdir(parents=True, exist_ok=True)
    log = db.with_suffix(".json")
    stats, checkpoints = {}, {}
    coord, market, start = connect(db, calendar.symbols, owner, hook, stack, resume)
    if start and coord.account.conn.execute(
            "SELECT MAX(trading_date) FROM session_inputs WHERE account_run_id=?", (RUN,)).fetchone()[0] != calendar.dates[start-1]:
        raise ValueError("resume calendar mismatch")
    stats.update(sessions=start, checkpoints=checkpoints)
    for i in range(start, len(calendar.dates)):
        date = calendar.dates[i]
        quotes = calendar.opening(date)
        context = stage(coord, market, date, quotes)
        audit = coord.session_inputs(opens=quotes, market_marks=context["market_marks"],
                                     fx_sources=context["fx_sources"])
        audit.update(bar=i, close_ts=date + "T23:59:59Z")
        # Use a session containing only a flip pair. Its close is committed
        # separately with the original audit intent, never a synthetic fill.
        marker = coord.account.conn.execute(
            "SELECT value_json FROM account_config WHERE account_run_id=? AND key='partial_flip'", (RUN,)).fetchone()
        if marker:
            audit = json.loads(marker[0])
            if audit["opens"] != quotes:
                raise ValueError("partial flip input mismatch")
        elif (restart and "between_flip_legs" not in checkpoints and
              [a.action for a in coord.pending] == ["flip_close", "flip_open"]):
            with transaction(coord.account.conn):
                coord.pending.pop()
                execute(coord, context)
                coord.account.conn.execute("INSERT INTO account_config VALUES (?,?,?,?)",
                    (RUN, "partial_flip", json.dumps(audit), context["ts_utc"]))
                seal(coord.account.conn)
            if hook:
                hook("partial_commit")
            coord.account.close()
            del coord, market
            gc.collect()
            coord, market, restored = connect(db, calendar.symbols, owner, hook, stack)
            context = stage(coord, market, date, quotes)
            if restored != i or [a.action for a in coord.pending] != ["flip_open"]:
                raise ValueError("momentum leg was not restored")
            checkpoints["between_flip_legs"] = date
            marker = True
        with transaction(coord.account.conn):
            if hook:
                hook("batch_start", audit)
            execute(coord, context)
            if marker:
                coord.account.conn.execute("DELETE FROM account_config WHERE account_run_id=? AND key='partial_flip'", (RUN,))
            audit["closes"] = calendar.closing(date)
            coord.complete(date, audit)
            market.update(date, audit["closes"])
            coord.record_daily_valuation(date=date, ts_utc=audit["close_ts"],
                marks=dict(market.last, _market=market.market), audit_inputs=audit)
            if i == len(calendar.dates) - 1:
                coord.finish()
            seal(coord.account.conn)
            refresh_writer_lock(coord.account.conn, account_run_id=RUN, owner=owner)
        if hook:
            hook("daily_commit", audit)
        if restart and set(checkpoints) != CHECKS:
            reasons = restart_reasons(coord, audit, calendar.symbols) - checkpoints.keys()
            if reasons:
                coord.account.close()
                del coord, market
                gc.collect()
                coord, market, restored = connect(db, calendar.symbols, owner, hook, stack)
                if restored != i + 1:
                    raise ValueError("incomplete restored session")
                checkpoints.update({k: date for k in sorted(reasons)})
        if (i + 1) % 1000 == 0 or i + 1 in (stop, len(calendar.dates)):
            mem = psutil.Process().memory_info()
            stats.update(sessions=i+1, date=date, checkpoints=checkpoints,
                         peak_rss_bytes=max(stats.get("peak_rss_bytes", 0), getattr(mem, "peak_wset", mem.rss)),
                         seconds=time.perf_counter() - started)
            log.write_text(json.dumps(stats, indent=2))
            print(db.name, date, i + 1, round(stats["seconds"], 1), flush=True)
        if i + 1 == stop:
            break
    stats["fills"] = coord.account.conn.execute("SELECT COUNT(*) FROM fills").fetchone()[0]
    stats["ending_cash"] = coord.account.cash_usd
    stats["open_positions"] = sum(p.quantity != 0 for p in coord.account.positions.values())
    release_writer_lock(coord.account.conn, account_run_id=RUN, owner=owner)
    coord.account.close()
    stats["sqlite_bytes"] = db.stat().st_size
    log.write_text(json.dumps(stats, indent=2))
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--data", default=ROOT / "m15_data", type=Path)
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--stop", type=int, help="stop after a committed number of union dates")
    args = parser.parse_args()
    calendar = Calendar.load(args.data)
    stats = replay(calendar, args.db, args.restart, args.resume, args.stop)
    with args.db.with_suffix(".quality.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=calendar.quality[0])
        writer.writeheader()
        writer.writerows(calendar.quality)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()

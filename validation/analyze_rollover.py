"""Offline only. Inspect a finished VALIDATE_MT5_ROLLOVER capture without MT5."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"src"), str(ROOT/"scripts")]
from scripts.run_backtest import POINTS


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat() if t is not None else None


def valid_quote(tick, opening, confirmed):
    source = tick.get("source_utc", -1)
    received = tick.get("ingestion_utc", -1)
    return (tick.get("valid") is True and opening <= source <= received
            and confirmed <= tick.get("request_utc", -1) <= received
            and received-source <= 300
            and 0 < tick.get("bid", 0) <= tick.get("ask", 0) < math.inf)


def matching(row, previous, opening):
    rates = row["rates"]
    raw = json.dumps(rates, sort_keys=True, allow_nan=False).encode()
    return (hashlib.sha256(raw).hexdigest() == row["fingerprint"]
            and [v["time"] for v in rates] == [previous, opening]
            and rates[1]["open"] > 0 and opening <= row["received"]
            and row["request"] <= row["received"] <= row["validation_start"] <= row["validation_end"])


def transition(db, symbol, previous, opening, samples):
    first = samples[0][1]
    key = symbol+"|"+first["broker"]
    issues = set()
    if any(b["received"]-a["received"] >= 300 for (_,a),(_,b) in zip(samples,samples[1:])
           if a["received"] < first["received"]+3600):
        issues.add("FOLLOW_UP_GAP")
    checks = db.execute("SELECT recorded,payload FROM candle_checks WHERE symbol=? "
                        "AND stamp=? AND successor=? AND state='FINALIZED' ORDER BY id",
                        (key, previous, opening)).fetchall()
    accepted = db.execute("SELECT payload FROM completed_d1 WHERE symbol=? AND stamp=?",
                          (key, previous)).fetchall()
    revisions = db.execute("SELECT stamp FROM revisions WHERE symbol=?", (key,)).fetchall()
    if any(t==previous for (t,) in revisions):
        issues.add("DISPUTED")
    if any(t!=previous for (t,) in revisions):
        issues.add("OTHER_SESSION_DISPUTE")
    if len(checks) != 1 or len(accepted) != 1:
        issues.add("MISSING_OR_DUPLICATE_FINALIZATION")
    logged = checks[0][0] if checks else None
    candidate = None
    if checks:
        body = json.loads(checks[0][1])
        candidate = body["candidate"].get(str(previous))
        if (not candidate or not accepted or json.loads(accepted[0][0]) != candidate[:5]
                or body["rollups"] != body["candidate"] or body["repeat"] != body["candidate"]
                or body["repeat_end"] != opening or not body["minute_count"]
                or body["witness"] != body["repeat_open"]):
            issues.add("JOURNAL_MISMATCH")
    confirmed = quote = None
    changed = {}
    holds = repeats = bad_clock = 0
    for sample, row in samples:
        if not matching(row, previous, opening) or row["broker"] != first["broker"]:
            issues.add("INCONSISTENT_WITNESS")
            continue
        if not sample["clock_ok"]:
            bad_clock += 1
        if candidate:
            bar = row["rates"][0]
            fields = ("open","high","low","close","spread","tick_volume")
            observed = [bar[k] for k in fields]
            observed[4] *= body["point"]
            for field,old,new in zip(fields,candidate,observed):
                if old!=new:
                    changed.setdefault(field,utc(row["received"]))
        if (row.get("error") or row.get("hold") or not sample["connected"]
                or row.get("check") != ["FINALIZED", previous, opening]):
            holds += 1
            continue
        if not row["validation_start"] <= row["validation_end"] <= sample["utc"]:
            issues.add("INVALID_SAMPLE_TIME")
            continue
        if not candidate:
            continue
        if observed != candidate:
            issues.add("PREDECESSOR_MISMATCH")
            continue
        if confirmed is None:
            # The journal timestamp precedes commit. Use the return from
            # refresh as the conservative upper bound on publication.
            if not opening <= logged <= row["validation_end"]:
                issues.add("INVALID_COMMIT_TIME")
                continue
            confirmed = row["validation_end"]
            if not sample["clock_ok"]:
                issues.add("CLOCK_UNVERIFIED_AT_CONFIRMATION")
            # capture() always takes this tick BEFORE refresh(), even on
            # clocks whose resolution makes both timestamps identical.
            continue
        repeats += 1
        tick = row.get("tick", {})
        if (quote is None and sample["clock_ok"] and row.get("quote") == "READY"
                and valid_quote(tick, opening, confirmed)
                and tick["ingestion_utc"] <= row["received"]):
            quote = tick["ingestion_utc"]
    if not repeats:
        issues.add("NO_REPEAT")
    if first["received"]-opening >= 300:
        issues.add("LATE_SUCCESSOR")
    if confirmed is None:
        issues.add("NO_CONFIRMED_SAMPLE")
    if quote is None:
        issues.add("NO_POST_CONFIRMATION_QUOTE")
    elif quote >= opening+300:
        issues.add("WINDOW_EXPIRED")
    if samples[-1][1]["received"]-first["received"] < 3600:
        issues.add("FOLLOW_UP_UNDER_ONE_HOUR")
    return dict(symbol=symbol, predecessor=utc(previous), opening=utc(opening),
                first_successor=utc(first["received"]), detection_s=first["received"]-opening,
                journal_time=utc(logged), finalization_by=utc(confirmed),
                confirmation_s=None if confirmed is None else confirmed-opening,
                first_qualifying_quote=utc(quote),
                remaining_s=None if quote is None else opening+300-quote,
                holds=holds, repeats=repeats, clock_failures=bad_clock,
                finalizations=len(checks), first_change_by_field=changed, issues=sorted(issues))


def overlap(db, reference, symbols):
    """Exact comparison over shared coverage. Never extend or alter either database."""
    results = []
    with closing(sqlite3.connect(Path(reference).resolve().as_uri()+"?mode=ro",uri=True)) as old:
        old.execute("BEGIN")
        if old.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("reference database integrity")
        for symbol in symbols:
            def series(c):
                return {(key,t):json.loads(payload) for key,t,payload in c.execute(
                    "SELECT symbol,stamp,payload FROM completed_d1 WHERE symbol LIKE ?",(symbol+"|%",))}
            a,b = series(old),series(db)
            keys = a.keys() & b.keys()
            changes = sorted(utc(t) for k,t in keys if a[k,t]!=b[k,t])
            missing = []
            if a and b:
                lower = max(min(t for k,t in values) for values in (a,b))
                upper = min(max(t for k,t in values) for values in (a,b))
                missing = sorted(utc(t) for k,t in a.keys() ^ b.keys() if lower<=t<=upper)
            results.append(dict(symbol=symbol,matched_keys=len(keys),changed=changes,
                                unmatched_within_overlap=missing))
    return results


def analyze(folder, universe=POINTS, reference=None):
    folder = Path(folder)
    records = [json.loads(line) for line in (folder/"samples.jsonl").read_text().splitlines()]
    if not records:
        raise ValueError("empty recording")
    symbols = sorted(universe)
    trace = defaultdict(list)
    errors = Counter()
    gaps = []
    durations = []
    last = None
    for rec in records:
        now = rec["utc"]
        if last is not None:
            if now <= last:
                errors["non_increasing_sample"] += 1
            if now-last > 0:
                gaps.append(now-last)
        last = now
        counts = Counter(r["symbol"] for r in rec["observations"])
        if set(counts)-set(symbols):
            errors["unexpected_symbol"] += 1
        for s in symbols:
            if counts[s] != 1:
                errors[s+" missing_or_duplicate"] += 1
        for r in rec["observations"]:
            s = r["symbol"]
            if "witness" not in r:
                errors[s+" observation_error"] += 1
                continue
            if "validation_end" not in r:
                raise ValueError("use a validation recording")
            if r.get("hold"):
                errors[s+" validation_hold"] += 1
            if r["quote"] != "READY":
                errors[s+" "+r["quote"]] += 1
            durations.append(r["validation_end"]-r["validation_start"])
            trace[s].append((rec, r))
    transitions, inventory = [], []
    with closing(sqlite3.connect((folder/"diagnostic.sqlite").resolve().as_uri()+"?mode=ro",
                                 uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("database integrity")
        revisions = [dict(symbol=k.split("|")[0], session=utc(t), detected=utc(a))
                     for k,t,a in db.execute("SELECT symbol,stamp,observed FROM revisions")]
        comparison = overlap(db,reference,symbols) if reference else None
        for s in symbols:
            rows = trace[s]
            changes = []
            for i in range(1,len(rows)):
                early, late = rows[i-1][1], rows[i][1]
                if late["witness"] < early["witness"]:
                    errors[s+" regressed_witness"] += 1
                if late["witness"] > early["witness"]:
                    changes.append(i)
                if bool(late.get("transition")) != (late["witness"] > early["witness"]):
                    errors[s+" inconsistent_transition"] += 1
            for i,j in zip(changes,changes[1:]+[len(rows)]):
                transitions.append(transition(db,s,int(rows[i-1][1]["witness"]),
                                              int(rows[i][1]["witness"]),rows[i:j]))
            inventory.append(dict(symbol=s,samples=len(rows),transitions=len(changes),
                                  last_open=utc(rows[-1][1]["witness"]) if rows else None,
                                  last_check=rows[-1][1].get("check") if rows else None,
                                  holds=sum(bool(r.get("hold")) for _,r in rows),
                                  duplicate_finalizations=db.execute(
                                      "SELECT count(*) FROM (SELECT stamp FROM candle_checks "
                                      "WHERE symbol LIKE ? AND state='FINALIZED' GROUP BY stamp HAVING count(*)>1)",
                                      (s+"|%",)).fetchone()[0],
                                  largest_gap_s=max((b[1]["received"]-a[1]["received"]
                                      for a,b in zip(rows,rows[1:])),default=None)))
    return dict(first_sample=utc(records[0]["utc"]),last_sample=utc(records[-1]["utc"]),
                samples=len(records),max_sample_gap_s=max(gaps,default=None),
                gaps_over_window=[dict(end=utc(b["utc"]),seconds=b["utc"]-a["utc"])
                                  for a,b in zip(records,records[1:]) if b["utc"]-a["utc"]>=300],
                disconnected=sum(not r["connected"] for r in records),
                clock_failed=sum(not r["clock_ok"] for r in records),
                anomalies=dict(errors),revisions=revisions,reference_overlap=comparison,
                validation_max_s=max(durations,default=None),
                validation_mean_s=sum(durations)/len(durations) if durations else None,
                instruments=inventory,events=transitions)


def main():
    base = Path.home()/".qtrading"/"rollover"
    parser = argparse.ArgumentParser()
    parser.add_argument("directory",nargs="?",type=Path)
    args = parser.parse_args()
    if args.directory:
        folder = args.directory
    else:
        source = max(base.glob("validation-*/samples.jsonl"),
                     key=lambda p:p.stat().st_mtime, default=None)
        if source is None:
            parser.error("No validation recording found")
        folder = source.parent
    reference = base.parent/"review-3f4"/"review-candidate.sqlite"
    report = analyze(folder, reference=reference if reference.is_file() else None)
    out = folder/("analysis-"+uuid.uuid4().hex+".json")
    with out.open("x") as fp:
        json.dump(report,fp,indent=2,allow_nan=False)
    print(folder.name,report["first_sample"],"to",report["last_sample"],"UTC")
    print("Samples",report["samples"],"clock failures",report["clock_failed"],
          "disconnects",report["disconnected"],"max gap (s)",report["max_sample_gap_s"])
    print("Revisions",len(report["revisions"]),"exceptions",report["anomalies"])
    differences = [r for r in report["reference_overlap"] or []
                   if not r["matched_keys"] or r["changed"] or r["unmatched_within_overlap"]]
    print("Reviewed prefix overlap:", "unavailable" if not report["reference_overlap"]
          else [r["symbol"] for r in differences] or "no differences in shared coverage")
    for event in report["events"]:
        print(event["symbol"],event["opening"],"confirmed by",event["finalization_by"],
              "remaining seconds",event["remaining_s"],event["issues"])
    missing = [r["symbol"] for r in report["instruments"] if not r["transitions"]]
    print("No observed transition:",", ".join(missing) or "none")
    print("Diagnostic only. No execution or approval. Private report:",out)
    if (missing or differences or not report["reference_overlap"]
            or report["revisions"] or report["anomalies"] or report["clock_failed"]
            or report["disconnected"] or any(r["duplicate_finalizations"] for r in report["instruments"])
            or any(e["issues"] for e in report["events"])):
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())

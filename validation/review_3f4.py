"""Read-only 3F.4 evidence check. Run on the private review directory only."""
import argparse
import math
import hashlib
import json
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from audit_mt5_3f3 import START, DAY, FIELDS, impact, publish


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest(rows):
    return hashlib.sha256(json.dumps(sorted(rows.items()), allow_nan=False).encode()).hexdigest()


def db(path):
    c = sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)
    check(c.execute("pragma integrity_check").fetchall() == [("ok",)], "integrity")
    return c


def bars(c, key):
    return {t: json.loads(v) for t,v in c.execute(
        "select stamp,payload from completed_d1 where symbol=? order by stamp", (key,))}


def identity(a, spec, symbol):
    check(str(a["broker"]) == symbol and json.loads(str(a["spec"])) == spec, "mapping or contract")
    feed = str(a["company"]), str(a["server"])
    check(all(feed), "unidentified source")
    return feed


def corroborate(a, spec, history, start):
    d, m = a["daily"], a["minutes"]
    for rows in (d,m):
        check(np.all(np.diff(rows["time"]) > 0) and rows[-1]["time"] <= a["received"], "timestamps")
    point = spec["point"]
    check(point == 10.**-spec["digits"], "precision")
    completed = {}
    for r in d[:-1]:
        o,h,l,c = [float(r[k]) for k in FIELDS[:4]]
        # Decimal display grid only. Payload equality below is always exact.
        check(0 < l <= min(o,c) <= max(o,c) <= h and r["spread"] >= 0 and
              r["tick_volume"] > 0 and all(abs(p-round(p,spec["digits"])) <= math.ulp(p)
              for p in (o,h,l,c)), "invalid daily price")
        completed[int(r["time"])] = [o,h,l,c,float(r["spread"])*point]
    check({t:v for t,v in completed.items() if t >= min(history)} == history, "history drift")
    check(d[-1]["open"] > 0 and m[-1]["time"] >= d[-1]["time"], "successor")
    for row, end in zip(d[:-1], d["time"][1:]):
        t = int(row["time"])
        if t < start:
            continue
        u = m[(m["time"] >= t) & (m["time"] < end)]
        check(len(u) and min(u["tick_volume"]) > 0 and
              [u[0]["open"],max(u["high"]),min(u["low"]),u[-1]["close"],min(u["spread"])*point]
              == history[t] and sum(u["tick_volume"]) == row["tick_volume"], "M1 mismatch")
    return completed, int(d[-1]["time"])


def preflight(item, current, reference):
    """Exact individual review binding. No approval or database mutation."""
    check(bool(reference.strip()) and item == current and item["classification"] in ("A","B"),
          "unbound review")


def verify(w):
    f = w.parent/"forensics-3f3"
    live, candidate = db(w/"original.sqlite"), db(w/"review-candidate.sqlite")
    oldpath = f/"preserved/check-v1/working.sqlite"
    old = db(oldpath)
    cold = [db(w/f"download{i}/cold.sqlite") for i in range(2)]
    specs = {s:spec for s,j,lo,hi,spec,data in map(json.loads,(f/"reads.jsonl").read_text().splitlines())}
    check(len(specs)==28 and not candidate.execute("select 1 from revisions").fetchone(), "inventory")
    manifest, summary, changes = [], [], []
    prior = list(live.execute("select * from decisions order by symbol,version"))
    check(len(prior)==7 and all(row in list(candidate.execute(
        "select * from decisions where symbol=?", (row[0],))) for row in prior), "prior records")
    source_hash = fingerprint(w/"original.sqlite")
    candidate_hash = fingerprint(w/"review-candidate.sqlite")
    feed = None
    originals, replacements = {}, {}
    for s,spec in sorted(specs.items()):
        key = s+"|"+s
        cad = s=="CADJPY"
        t = START-DAY if cad else START
        src = old if cad else live
        a,b = bars(live,key),bars(candidate,key)
        a[t] = bars(src,key)[t]
        originals[s],replacements[s] = a,b
        check(list(a)==list(b) and max(b)==START and len(b)>=2096, s+" coverage")
        journal = src.execute("select stamp,old,new from revisions where symbol=?", (key,)).fetchall()
        diffs = [k for k in b if a[k]!=b[k]]
        check(diffs==([t] if journal else []) and
              [(k,json.loads(x),json.loads(y)) for k,x,y in journal]==[(k,a[k],b[k]) for k in diffs], s+" dispute")
        series = digest(b)
        for token, in candidate.execute("select digest from decisions where symbol=?", (key,)):
            left,right = token.split(":")
            if left!="pending":
                check(digest({k:v for k,v in b.items() if k<=int(right)})==left, "approved prefix")
        if diffs:
            pending = candidate.execute("select digest from decisions where symbol=? order by version desc",(key,)).fetchone()
            check(pending==("pending:"+series,), s+" pending binding")
        previous = None
        for i in range(2):
            with np.load(w/f"download{i}/{s}.npz") as sample:
                ident = identity(sample,spec,s)
                feed = feed or ident
                check(feed==ident, "server mismatch")
                history, successor = corroborate(sample,spec,b,t)
                if previous:
                    check(previous=={k:v for k,v in history.items() if k>=min(previous)}, "window drift")
                previous = history
                check(cold[i].execute("select state,stamp,successor from candle_checks where symbol=? order by id desc",
                                      (key,)).fetchone()==("FINALIZED",START,successor), "production validation")
                check(bars(cold[i],key)==dict(list(b.items())[-2096:]), "cold cache")
        fields = ",".join(k for k,x,y in zip(FIELDS,a[t],b[t]) if x!=y)
        status = dict(symbol=s,session="2026-12-28" if cad else "2026-12-29",fields=fields,
                      classification="A" if diffs else "control",downloads=2,minute_match=True,
                      subsequent_completed=int(cad),approval="PENDING" if diffs else "unchanged")
        summary.append(status)
        if diffs:
            ticks = np.load(f/("CADJPY28.ticks.npy" if cad else s+".ticks.npy"))
            cutoff = int(ticks[ticks["bid"]==a[t][3]]["time_msc"][-1]) if cad else 1798566802311
            minute = cutoff//60000*60
            u = np.load(w/f"download0/{s}.npz")["minutes"]
            u = u[(u["time"]>=t)&(u["time"]<minute)]
            tail = ticks[(ticks["time"]>=minute)&(ticks["time_msc"]<=cutoff)]["bid"]
            check([u[0]["open"],max(max(u["high"]),max(tail)),min(min(u["low"]),min(tail)),tail[-1]]==a[t][:4],
                  s+" original prefix")
            manifest.append(dict(**status,company=feed[0],server=feed[1],mapping=key,contract=spec,
                source=source_hash,original=fingerprint(oldpath) if cad else source_hash,
                database=candidate_hash,candidate="review-candidate.sqlite",digest=series,
                original_close=a[t][3],replacement_close=b[t][3],
                points=str((Decimal(str(b[t][3]))-Decimal(str(a[t][3])))/Decimal(str(spec["point"]))),
                evidence=[f"download{i}/{s}.npz" for i in range(2)],
                rationale="Earlier partial OHLC, successor and full minute aggregate agree with replacement",
                uncertainty="One terminal feed. Prefix match is less distinctive for CADJPY."))
    check(len(manifest)==18,"unexpected dispute count")
    for item in manifest:
        s=item["symbol"]
        q=s[3:]
        fx="USD" if q=="USD" else "USD"+q if q in ("CAD","CHF","JPY") else q+"USD"
        for end in ([START-DAY,START] if s=="CADJPY" else [START]):
            x,y=[[v[3] for k,v in group[s].items() if k<=end] for group in (originals,replacements)]
            row=impact(s,end,x,y,dict(fx_source=fx,fx_changed=fx!="USD" and originals[fx][end]!=replacements[fx][end]))
            changes.append(row)
            if row["session"]==item["session"]:
                item.update(regime_changed=row["regime_change"],signal_changed=row["decision_change"])
    return manifest,summary,changes


def verify_request(items, current, requests):
    check(len(items)==len(current) and items==current, "manifest changed")
    seen=set()
    for request in requests:
        symbol=request["symbol"]
        check(symbol not in seen, "duplicate request")
        seen.add(symbol)
        matches=[r for r in current if (r["symbol"],r["session"],r["digest"])==
                 (symbol,request["session"],request["digest"])]
        check(len(matches)==1, "unknown decision")
        preflight(next(r for r in items if r["symbol"]==symbol), matches[0], request["reference"])
    check(seen, "empty request")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--check", type=Path, help="Private JSON decision list, verify only")
    args=parser.parse_args()
    folder=Path.home()/".qtrading/review-3f4"
    items,summary,changes=verify(folder)
    if args.check:
        verify_request(json.loads((folder/"review.json").read_text()),items,json.loads(args.check.read_text()))
        print("Bindings match. No approval applied.")
        sys.exit()
    with (folder/"review.json").open("x") as stream:
        json.dump(items,stream,indent=2)
    publish(folder,"validation",summary)
    publish(folder,"impact",changes)

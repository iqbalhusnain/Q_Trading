"""Private, append-only pre-activation review receipts. Never edits market rows."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
from contextlib import closing

from .readiness import digest

ROOT = Path.home()/".qtrading"/"review-3f5"
TAG = "RECEIPT_V1:"
APPLICATION_ID = 0x51545235
MANIFEST = "86cea973606145a29219caafc0bc0ba268688eeab6fb80808b5827400d074cf4"


def encode(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def validate(item):
    require(all(isinstance(item[k],str) and item[k].strip()
                for k in ("company","server","symbol","broker","session")), "identity")
    require(re.fullmatch("[A-Z]{6}",item["symbol"]), "symbol")
    dt=datetime.strptime(item["session"],"%Y-%m-%d").replace(tzinfo=timezone.utc)
    require(dt.timestamp()==item["stamp"] and item["stamp"]<=item["cutoff"],"session")
    old,new=item["original"],item["replacement"]
    require(len(old)==len(new) and len(new) in (5,6) and old!=new,"observation")
    for bar in (old,new):
        o,h,l,c,sp=bar[:5]
        require(all(math.isfinite(x) for x in bar) and 0<l<=min(o,c)<=max(o,c)<=h and sp>=0,"OHLC")
        if len(bar)==6:
            require(type(bar[5]) is int and bar[5]>0,"tick volume")
    fields=["series","evidence","original_binding","manifest"]
    if len(new)==6:
        fields.extend(["original_minutes","replacement_minutes"])
        require(item["original_minutes"]!=item["replacement_minutes"],"unchanged witness")
    require(all(re.fullmatch("[0-9a-f]{64}",item.get(k,"")) for k in fields),"digest")
    return item


def seal(key, body):
    return hmac.new(key,encode(body),"sha256").hexdigest()


def verify_receipt(receipt, expected, key, scope):
    validate(expected)
    body=receipt["body"]
    require(len(key)==32 and body["version"]==1 and body["scope"]==scope,"wrong authorization scope")
    require(hmac.compare_digest(receipt["mac"],seal(key,body)),"tampered receipt")
    require(encode(body["item"])==encode(expected),"review changed")
    require(body["reference"].strip() and body["reason"].strip() and body["confirmed"] is True,"missing authorization")
    return receipt["mac"]


def open_book(folder, create=False):
    folder=Path(folder)
    secret=folder/"operator.key"
    path=folder/"receipts.sqlite"
    require(secret.exists()==path.exists(),"incomplete operator store")
    if create and not secret.exists() and not path.exists():
        with secret.open("xb") as f:
            f.write(secrets.token_bytes(32))
    key=secret.read_bytes()
    require(len(key)==32,"missing operator key")
    uri=path.resolve().as_uri()+("?mode=rwc" if create else "?mode=ro")
    db=sqlite3.connect(uri,uri=True)
    if create:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS receipts(
          symbol TEXT,session TEXT,payload TEXT NOT NULL,mac TEXT UNIQUE NOT NULL,
          PRIMARY KEY(symbol,session))""")
        for action in ("DELETE","UPDATE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{action} BEFORE {action}
                       ON receipts BEGIN SELECT RAISE(ABORT,'immutable receipt'); END""")
    return db,key


def lookup(db,symbol,session):
    row=db.execute("SELECT payload,mac FROM receipts WHERE symbol=? AND session=?",(symbol,session)).fetchone()
    return None if not row else dict(body=json.loads(row[0]),mac=row[1])


def issue(db,key,item,reference,reason,confirmation,*,scope):
    """Idempotent issuance only. The caller supplies a reviewed, independently bound item."""
    validate(item)
    s,t=item["symbol"],item["session"]
    require(scope in ("LAB","OPERATOR") and confirmation==f"{scope} APPROVE {s} {t}","confirmation")
    require(reference.strip() and reason.strip(),"decision reference and reason required")
    require(len(key)==32,"operator key")
    with db:
        db.execute("BEGIN IMMEDIATE")
        prior=lookup(db,s,t)
        if prior:
            verify_receipt(prior,item,key,scope)
            require(prior["body"]["reference"]==reference and prior["body"]["reason"]==reason,"conflicting decision")
            return prior
        body=dict(version=1,scope=scope,item=item,reference=reference,reason=reason,
                  confirmed=True,utc=datetime.now(timezone.utc).isoformat())
        mac=seal(key,body)
        db.execute("INSERT INTO receipts VALUES (?,?,?,?)",(s,t,encode(body).decode(),mac))
        return dict(body=body,mac=mac)


def bind(cache, book, key, items, scope):
    """One transaction on an isolated candidate. No edits to accepted OHLC or previous decisions."""
    from .market_cache import load
    import time
    require(scope in ("OPERATOR","LAB") and items,"empty or invalid scope")
    if scope=="LAB":
        require(not cache.execute("PRAGMA database_list").fetchone()[2],"laboratory requires memory")
    else:
        require(len(items)==28 and book.execute("SELECT count(*) FROM receipts").fetchone()[0]==28,
                "incomplete operator batch")
    seen=set()
    with cache:
        cache.execute("BEGIN IMMEDIATE")
        for item in sorted(items,key=lambda x:(x["stamp"],x["symbol"])):
            s,session=item["symbol"],item["session"]
            require((s,session) not in seen,"duplicate review")
            seen.add((s,session))
            receipt=lookup(book,s,session)
            require(receipt,"missing individual receipt")
            mac=verify_receipt(receipt,item,key,scope)
            k=s+"|"+item["broker"]
            hist=load(cache,k)
            prefix={t:v for t,v in hist.items() if t<=item["cutoff"]}
            require(prefix and max(prefix)==item["cutoff"] and digest(prefix)==item["series"] and
                    hist.get(item["stamp"])==item["replacement"][:5],"changed candidate")
            require(not cache.execute("SELECT 1 FROM revisions WHERE symbol=?",(k,)).fetchone(),"disputed cache")
            if len(item["replacement"])==6:
                witness=cache.execute("SELECT payload FROM candle_checks WHERE symbol=? AND state='FINALIZED' AND stamp=?",
                                      (k,item["stamp"])).fetchone()
                require(witness,"missing volume witness")
                b=json.loads(witness[0])
                require(b["candidate"][str(item["stamp"])]==item["replacement"] and
                        b["minute_sha256"]==item["replacement_minutes"],"volume or minute evidence changed")
            previous=cache.execute("SELECT version,digest,reason FROM decisions WHERE symbol=? ORDER BY version DESC LIMIT 1",
                                   (k,)).fetchone()
            if cache.execute("SELECT 1 FROM decisions WHERE symbol=? AND reason=?",(k,TAG+mac)).fetchone():
                continue
            version=previous[0] if previous else 0
            if previous and previous[1].startswith("pending:"):
                require(previous[1]=="pending:"+item["series"],"earlier review still pending")
            else:
                if previous:
                    token,cut=previous[1].split(":")
                    require(int(cut)<item["cutoff"] and digest({t:v for t,v in hist.items() if t<=int(cut)})==token,
                            "invalid prior prefix")
                version+=1
                cache.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",
                              (k,version,"pending:"+item["series"],"receipt review",time.time()))
            cache.execute("INSERT INTO decisions VALUES(?,?,?,?,?)",
                          (k,version+1,item["series"]+":"+str(item["cutoff"]),TAG+mac,time.time()))
        cache.execute(f"PRAGMA application_id={APPLICATION_ID}")
        check_cache(cache,book,key,scope)


def check_cache(cache,book,key,scope,identity=None):
    """Verify all receipt links, including older prefixes beneath subsequent rows."""
    from .market_cache import load
    if scope=="LAB":
        require(not cache.execute("PRAGMA database_list").fetchone()[2],"LAB scope on disk")
    links=list(cache.execute("SELECT symbol,digest,reason FROM decisions WHERE reason LIKE ?",(TAG+"%",)))
    require(len(links)==book.execute("SELECT count(*) FROM receipts").fetchone()[0]>0,"incomplete links")
    if scope=="OPERATOR":
        require(len(links)==28,"incomplete review")
        directory=ROOT/"decisions-for-review"
        raw=(directory/"manifest.json").read_bytes()
        require(hashlib.sha256(raw).hexdigest()==MANIFEST,"changed manifest")
        catalog={v["file"]:v for v in json.loads(raw)}
    seen=set()
    for k,token,reason in links:
        mac=reason[len(TAG):]
        row=book.execute("SELECT symbol,session FROM receipts WHERE mac=?",(mac,)).fetchone()
        require(row and mac not in seen,"receipt missing or duplicate")
        seen.add(mac)
        receipt=lookup(book,*row)
        item=receipt["body"]["item"]
        verify_receipt(receipt,item,key,scope)
        require(tuple(row)==(item["symbol"],item["session"]) and k==item["symbol"]+"|"+item["broker"],
                "symbol or session mismatch")
        if scope=="OPERATOR":
            name=item["symbol"]+"-"+item["session"]+".json"
            entry=catalog[name]
            data=(directory/name).read_bytes()
            require(item["manifest"]==MANIFEST and
                    hashlib.sha256(data).hexdigest()==entry["evidence_sha256"]==item["evidence"]
                    and item["series"]==entry["series_sha256"],"changed receipt evidence")
            pack=json.loads(data)
            require(all(pack[f]==item[f] for f in ("company","server","original","replacement")) and
                    pack["mapping"]==k,"wrong feed or observation")
        if identity is not None:
            require(identity==(item["company"],item["server"]),"feed identity")
        hist=load(cache,k)
        prefix={t:v for t,v in hist.items() if t<=item["cutoff"]}
        require(token==item["series"]+":"+str(item["cutoff"]) and digest(prefix)==item["series"] and
                prefix.get(item["stamp"])==item["replacement"][:5],"prefix mismatch")
        if len(item["replacement"])==6:
            rows=list(cache.execute("SELECT payload FROM candle_checks WHERE symbol=? AND stamp=? AND state='FINALIZED'",
                                    (k,item["stamp"])))
            require(len(rows)==1,"witness count")
            body=json.loads(rows[0][0])
            require(body["candidate"]==body["rollups"]==body["repeat"] and
                    body["candidate"][str(item["stamp"])]==item["replacement"] and
                    body["minute_sha256"]==item["replacement_minutes"],"volume or minute mismatch")
    return True


def verify_links(cache,identity=None):
    marked=cache.execute("PRAGMA application_id").fetchone()[0]==APPLICATION_ID
    signed=cache.execute("SELECT 1 FROM decisions WHERE reason LIKE ?",(TAG+"%",)).fetchone()
    if not marked and not signed:
        return False  # Legacy five-field reviews retain their existing validation.
    require(marked and signed,"receipt marker")
    book,key=open_book(ROOT)
    with closing(book):
        check_cache(cache,book,key,"OPERATOR",identity)
    return True

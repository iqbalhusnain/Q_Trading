"""Review and sign individual receipts only. No trading, promotion or activation."""
import argparse
from contextlib import closing
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from validation.check_revision_packages import review,binding
from validation.review_3f4 import db,fingerprint,check,START,DAY
from validation.overnight_minute_check import verify as verify_minutes
from qtrading.paper.market_data.receipts import ROOT as PRIVATE,MANIFEST,open_book,issue,lookup,validate,verify_receipt


def reviewed(home):
    review(home)
    base=home/"review-3f5"
    folder=base/"decisions-for-review"
    manifest=folder/"manifest.json"
    check(fingerprint(manifest)==MANIFEST,"unreviewed manifest")
    items=[]
    with closing(db(home/"overnight-review-31"/"diagnostic.sqlite")) as raw:
        for r in json.loads(manifest.read_text()):
            path=folder/r["file"]
            check(fingerprint(path)==r["evidence_sha256"],"changed item")
            pack=json.loads(path.read_text())
            info=pack["summary"]
            s,session=info["symbol"],info["date"]
            t=int(datetime.fromisoformat(session).replace(tzinfo=timezone.utc).timestamp())
            recent=t==START+DAY
            item=dict(symbol=s,session=session,stamp=t,cutoff=t if recent else START,
                      company=pack["company"],server=pack["server"],broker=pack["mapping"].split("|")[1],
                      original=pack["original"],replacement=pack["replacement"],
                      original_binding=pack["original_binding"] if recent else pack["previous"]["original"],
                      series=r["series_sha256"],evidence=r["evidence_sha256"],manifest=MANIFEST,
                      fields=info["fields"],regime=info["regime"],signal=info["eligible_change"])
            if recent:
                row,=raw.execute("SELECT payload FROM candle_checks WHERE symbol=? AND stamp=? AND state='FINALIZED'",
                                 (pack["mapping"],t))
                body=json.loads(row[0])
                check(binding(body)==item["original_binding"],"original changed")
                # Both independent fresh windows must reproduce the full original minute fingerprint.
                first,second=[verify_minutes(base,s,body,i) for i in (0,1)]
                check(first==second and first[0]!="unchanged","minute binding")
                item.update(original_minutes=body["minute_sha256"],replacement_minutes=first[1])
            items.append(validate(item))
    return items


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decide",nargs=2,metavar=("SYMBOL","YYYY-MM-DD"))
    args=parser.parse_args()
    items=reviewed(PRIVATE.parent)
    if args.decide:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError("interactive console required")
        symbol,session=args.decide
        item,=[v for v in items if (v["symbol"],v["session"])==(symbol,session)]
        print("Pre-activation initialization only. No promotion or trading.")
        for key,value in item.items():
            if key not in ("company","server"):
                print(key,value)
        phrase=f"OPERATOR APPROVE {symbol} {session}"
        print("Fields are open, high, low, close, price spread and, where present, tick volume.")
        ref=input("Unique decision reference > ").strip()
        reason=input("Reason for accepting this item > ").strip()
        if not ref or not reason or input(f"Type {phrase} or press Enter to cancel > ")!=phrase:
            print("Cancelled. No decision written.")
            return
        # Recheck after human review to close the edit-during-prompt gap.
        check(item in reviewed(PRIVATE.parent),"evidence changed during review")
        book,key=open_book(PRIVATE,create=True)
        with closing(book):
            decision=issue(book,key,item,ref,reason,phrase,scope="OPERATOR")
            print("Signed receipt",verify_receipt(decision,item,key,"OPERATOR"))
        return
    exists=(PRIVATE/"receipts.sqlite").exists()
    check(exists==(PRIVATE/"operator.key").exists(),"incomplete receipt store")
    book,key=open_book(PRIVATE) if exists else (None,None)
    try:
        count=0
        for item in items:
            s,t=item["symbol"],item["session"]
            receipt=lookup(book,s,t) if exists else None
            if receipt:
                verify_receipt(receipt,item,key,"OPERATOR")
                count+=1
            print(s,t,item["fields"],"verified receipt" if receipt else "pending")
        if exists:
            check(count==book.execute("SELECT count(*) FROM receipts").fetchone()[0],"unknown receipt")
        print(count,"verified operator receipts out of",len(items))
    finally:
        if book:
            book.close()


if __name__=="__main__":
    main()

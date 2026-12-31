"""Read-only 3F.5 package integrity and evidence verification. Cannot approve."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from validation.review_3f4 import (DAY, START, bars, check, corroborate, db, digest,
                                   fingerprint, verify)


def binding(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,allow_nan=False).encode()).hexdigest()


def check_item(item, record):
    info=item["summary"]
    name=info["symbol"]+"-"+info["date"]+".json"
    check(record["file"]==name and record["state"]=="PENDING", "identity or state")
    check(item["candidate_series_digest"]==record["series_sha256"], "wrong series")
    check(item["original"]!=item["replacement"], "no difference")
    if info["group"]=="new":
        check(len(item["original"])==len(item["replacement"])==6, "missing volume")
    return info["symbol"],info["date"]


def review(home):
    prior=home/"review-3f4"
    base=home/"review-3f5"
    folder=base/"decisions-for-review"
    manifest=folder/"manifest.json"
    records=json.loads(manifest.read_text())
    old={v["symbol"]:v for v in verify(prior)[0]}
    check(list(old.values())==json.loads((prior/"review.json").read_text()), "prior evidence")
    expected={(s,v["session"]) for s,v in old.items()}
    overnight=home/"overnight-review-31"
    end=START+DAY
    with closing(db(overnight/"diagnostic.sqlite")) as raw, closing(db(prior/"review-candidate.sqlite")) as candidate:
        changes=set()
        witnesses=raw.execute("SELECT symbol,payload FROM candle_checks WHERE stamp=? "
                              "AND state='FINALIZED'",(end,)).fetchall()
        check(len(witnesses)==len({k for k,_ in witnesses})==28,"finalization inventory")
        for key,payload in witnesses:
            symbol=key.split("|")[0]
            check(key==symbol+"|"+symbol and symbol.isalpha(),"original mapping")
            original=json.loads(payload)["candidate"][str(end)]
            for i in range(2):
                with np.load(base/str(i)/(symbol+".npz"),allow_pickle=False) as window:
                    bar=window["daily"][-2]
                    check(bar["time"]==end,"missing completed session")
                    point=json.loads(str(window["spec"]))["point"]
                    current=[float(bar[x]) for x in ("open","high","low","close")]
                    current.extend([float(bar["spread"])*point,int(bar["tick_volume"])])
                    if i==0:
                        first=current
                    check(first==current,"unstable replacement")
                    if current!=original:
                        changes.add((symbol,"2026-12-30"))
        check(all((s.split("|")[0],"2026-12-30") in changes for s, in raw.execute(
            "SELECT DISTINCT symbol FROM revisions WHERE stamp=?",(end,))),"journal conflict")
        actual=set()
        for record in records:
            file=folder/record["file"]
            check(file.resolve().parent==folder.resolve() and file.suffix==".json","unexpected file")
            check(fingerprint(file)==record["evidence_sha256"], "changed evidence")
            item=json.loads(file.read_text())
            s,date=check_item(item,record)
            check((s,date) not in actual and len(s)==6 and s.isalpha(), "duplicate or invalid symbol")
            actual.add((s,date))
            k=s+"|"+s
            check(item["mapping"]==k and all(item[x]==old["CADJPY"][x] for x in ("company","server")),
                  "feed mismatch")
            t=int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())
            hist=bars(candidate,k)
            check(hist and max(hist)==START,"review prefix")
            if t==end:
                row,=raw.execute("SELECT payload FROM candle_checks WHERE symbol=? AND stamp=? "
                                 "AND state='FINALIZED'",(k,t))
                witness=json.loads(row[0])
                check(binding(witness)==item["original_binding"] and
                      witness["candidate"][str(t)]==item["original"], "original witness")
                hist[t]=item["replacement"][:5]
            else:
                check((s,date) in expected and item["previous"]==old[s] and
                      item["replacement"]==hist[t], "wrong prior review")
                source=prior/"original.sqlite" if s!="CADJPY" else home/"forensics-3f3/preserved/check-v1/working.sqlite"
                with closing(db(source)) as original:
                    check(bars(original,k)[t]==item["original"],"original mismatch")
            check(digest(hist)==record["series_sha256"], "candidate mismatch")
            check(len(item["evidence"])==2, "retrieval count")
            for i,e in enumerate(item["evidence"]):
                path=base/str(i)/(s+".npz")
                check(path==base/e["path"] and fingerprint(path)==e["sha256"], "changed retrieval")
                with np.load(path,allow_pickle=False) as sample:
                    check(json.loads(str(sample["spec"]))==item["spec"],"contract mismatch")
                    last=sample["daily"][-2]
                    check(last["time"]==end,"session changed")
                    if t==end:
                        check(int(last["tick_volume"])==item["replacement"][5],"wrong volume")
                    prices=[float(last[x]) for x in ("open","high","low","close")]
                    prices.append(float(last["spread"])*item["spec"]["point"])
                    if s in old:
                        check(old[s]["contract"]==item["spec"],"historical contract")
                    if t!=end and prices!=bars(raw,k)[end]:
                        check((s,"2026-12-30") in {(r["file"][:6],r["file"][7:17]) for r in records},
                              "unreviewed successor change")
                    corroborate(sample,item["spec"],{**hist,end:prices},t)
                    check(item["replacement"][:5]==({**hist,end:prices})[t],"fresh mismatch")
            ticks=base/"ticks"/(s+".npy")
            check(fingerprint(ticks)==item["ticks"],"changed ticks")
            q=np.load(ticks,allow_pickle=False)
            q=q[(q["time"]>=t)&(q["time"]<t+DAY)]
            b=q["bid"]
            point=item["spec"]["point"]
            check(len(b)>0 and [b[0],max(b),min(b),b[-1]]==item["replacement"][:4] and
                  min(np.rint((q["ask"]-b)/point))*point==item["replacement"][4],"tick mismatch")
        check(actual==expected|changes and len(actual)==28,"review inventory")
    print(len(actual),"verified review packages. This check does not issue authorization.")
    print("Private manifest SHA-256",fingerprint(manifest))


if __name__=="__main__":
    review(Path.home()/".qtrading")

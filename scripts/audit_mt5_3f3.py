"""Read private 3F.3 snapshots offline. Only derived evidence goes to results."""
import argparse
from contextlib import ExitStack, closing
import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from qtrading.paper.market_data.market_cache import load, open_cache, refresh

DAY=86400
START=int(datetime(2026,12,29,tzinfo=timezone.utc).timestamp())
FIELDS=("open","high","low","close","spread")


def utc(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).isoformat()


def publish(folder,name,rows):
    with (folder/(name+".csv")).open("w",newline="") as fp:
        writer=csv.DictWriter(fp,list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def metrics(prices):
    # Independent trailing calculation, including the current observation
    # in the 2000-bar window but excluding it from the comparison set.
    p=np.array(prices,dtype=float)
    def z(x):
        w=x[-96:]
        return (w[-1]-w.mean())/w.std(ddof=1)
    def stats(v):
        assert len(v)>=2000 and np.isfinite(v[-2000:]).all()
        rank=float((v[-1]>v[-2000:-1]).mean())
        return float(v[-1]),rank,int(rank>=1/3)+int(rank>=2/3)
    dif=np.diff(p)
    er,ep,trend=stats(abs(p[96:]-p[:-96])/np.convolve(abs(dif),np.ones(96),"valid"))
    vol,vp,risk=stats(np.lib.stride_tricks.sliding_window_view(dif/p[1:],63).std(axis=1,ddof=1))
    prev,cur=z(p[:-1]),z(p)
    cross=-1 if prev>-2>=cur else 1 if prev<2<=cur else 0
    eligible=cross if trend==risk==2 else 0
    return dict(z=float(cur),er=er,vol=vol,er_percentile=ep,vol_percentile=vp,
                trend=trend,vol_regime=risk,cross=cross,eligible=eligible,
                flat_entry=-eligible,repeat_flip_sign=eligible,exit_shift_bars=0)


def impact(symbol,session,original,corrected,fx):
    a,b=metrics(original),metrics(corrected)
    return dict(symbol=symbol,session=utc(session)[:10],
                **{"original_"+k:v for k,v in a.items()},
                **{"revised_"+k:v for k,v in b.items()},
                regime_change=(a["trend"],a["vol_regime"])!=(b["trend"],b["vol_regime"]),
                decision_change=a["eligible"]!=b["eligible"],**fx)


def analyze(w,out):
    with ExitStack() as stack:
        def read(name):
            path=(w/name).resolve()
            return stack.enter_context(closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)))
        cache=read("preserved/paper-console/feed.sqlite")
        monitor=read("preserved/paper-console/monitor.sqlite")
        old=read("preserved/check-v1/working.sqlite")
        first,repeat=read("fresh0.sqlite"),read("fresh1.sqlite")
        reads={(s,j):(lo,hi,spec,raw) for s,j,lo,hi,spec,raw in
               map(json.loads,(w/"reads.jsonl").read_text().splitlines())}
        original={}
        replaced={}
        ticks={}
        keys=[r[0] for r in cache.execute("SELECT symbol FROM sessions ORDER BY symbol")]
        for key in keys:
            s,broker=key.split("|")
            assert s==broker
            original[s]=load(cache,key)[START]
            fresh=load(first,key)
            assert fresh==load(repeat,key)
            replaced[s]=fresh[START]
            ticks[s]=np.load(w/(s+".ticks.npy"),allow_pickle=False)
        disputed={k for k in original if original[k]!=replaced[k]}
        controls=original.keys()-disputed
        # Sweep every distinct millisecond event in the preselected power-event interval.
        times=np.unique(np.concatenate([v["time_msc"] for v in ticks.values()]))
        def match(s):
            q=ticks[s]
            indices=np.searchsorted(q["time_msc"],times,"right")-1
            return (indices>=0)&(q["bid"][indices]==original[s][3])
        scores=sum(match(s) for s in disputed)
        index=int(np.argmax(scores))
        cutoff=int(times[index])
        common=np.flatnonzero(scores==len(disputed))
        assert len(common) and np.all(np.diff(common)==1)
        window=dict(start=utc(cutoff/1000),end_exclusive=utc(int(times[common[-1]+1])/1000),
                    disputed_matches=int(scores[index]),controls_matching=sum(bool(match(s)[index]) for s in controls),
                    searched_events=len(times),search_start=utc(int(times[0])/1000),search_end=utc(int(times[-1])/1000))
        summary=[];timing=[];strategy=[];replay=[];private=[]
        def fx(s):
            quote=s[3:]
            src="USD" if quote=="USD" else "USD"+quote if quote in ("CAD","CHF","JPY") else quote+"USD"
            def rate(prices):
                if src=="USD":return 1.
                p=prices[src][3]
                return 1/p if src.startswith("USD") else p
            return dict(fx_source=src,conversion_delta=rate(replaced)-rate(original),
                        disputed_fx=src in disputed)
        for key in keys:
            s=key[:6]
            a,b=original[s],replaced[s]
            lo,hi,spec,short=reads[s,0]
            lo2,hi2,spec2,other=reads[s,1]
            assert spec==spec2
            point=spec["point"]
            for sample in (short,other):
                assert sample[-2][0]==START and sample[-1][0]==START+DAY
                assert sample[-2][1:5]+[sample[-2][6]*point]==b
            minutes=np.load(w/(s+".npy"),allow_pickle=False)
            u=minutes[(minutes["time"]>=START)&(minutes["time"]<START+DAY)]
            q=ticks[s]
            minute=cutoff//60000*60
            partial=u[u["time"]<minute]
            tail=q[(q["time"]>=minute)&(q["time_msc"]<=cutoff)]
            bid=q["bid"][np.searchsorted(q["time_msc"],cutoff,"right")-1]
            prefix=[partial[0]["open"],max(partial["high"].max(),tail["bid"].max()),
                    min(partial["low"].min(),tail["bid"].min()),bid]
            full=[u[0]["open"],max(u["high"]),min(u["low"]),u[-1]["close"],min(u["spread"])*point]
            assert full==b and sum(u["tick_volume"])==short[-2][5]
            journal=cache.execute("SELECT old,new,observed FROM revisions WHERE symbol=? AND stamp=?",
                                  (key,START)).fetchall()
            assert bool(journal)==(s in disputed)
            if journal:
                assert all(json.loads(o)==a and json.loads(n)==b for o,n,_ in journal)
            deltas={}
            for field,x,y in zip(FIELDS,a,b):
                diff=abs(Decimal(str(x))-Decimal(str(y)))
                deltas[field+"_abs"]=float(diff)
                deltas[field+"_points"]=float(diff/Decimal(str(point)))
            summary.append(dict(symbol=s,disputed=s in disputed,**deltas,
                earlier_tick=bool((q["bid"]==a[3]).any()),earlier_m1_close=bool((u["close"][:-1]==a[3]).any()),
                at_cutoff=bool(match(s)[index]),prefix_ohlc=prefix==a[:4],revised_m1=full==b,
                later_lower=bool(np.any(u[u["time"]>minute]["low"]<a[2])),
                later_higher=bool(np.any(u[u["time"]>minute]["high"]>a[1])),
                original_matches_prefix_min_spread=min(u[u["time"]<=minute]["spread"])*point==a[4]))
            ingest=cache.execute("SELECT ingested FROM completed_d1 WHERE symbol=? AND stamp=?",(key,START)).fetchone()[0]
            obs=monitor.execute("SELECT observed,status FROM observations WHERE symbol=? AND opening=?",(s,START+DAY)).fetchone()
            timing.append(dict(symbol=s,source=utc(START),successor=utc(START+DAY),
                refresh_start=utc(ingest),monitor_observed=obs[0],initial_status=obs[1],
                detection=utc(journal[0][2]) if journal else "",
                delay_s=round(journal[0][2]-ingest,3) if journal else "",
                retrieval1_start=utc(lo),retrieval1_end=utc(hi),retrieval2_start=utc(lo2),retrieval2_end=utc(hi2)))
            history=[v[3] for v in load(cache,key).values()]
            strategy.append(impact(s,START,history,history[:-1]+[b[3]],fx(s)))
            private.append(dict(symbol=s,original=a,revised=b,delta=[y-x for x,y in zip(a,b)]))
            # Replay retained prices with a matched successor and M1 evidence.
            # Old tick volumes were not logged. Give both views the final D1
            # volume so that rejection cannot be attributed to a volume mismatch.
            class Source:
                def daily(self,name,count):
                    return [dict(time=START,**dict(zip(FIELDS,a[:4]+[round(a[4]/point)])),
                                 tick_volume=int(short[-2][5])),dict(time=START+DAY,open=short[-1][1])]
                def minutes(self,name,count):
                    return minutes[minutes["time"]>=START]
            with closing(open_cache(":memory:")) as db:
                try:
                    refresh(db,Source(),key,s,point,START+DAY+1)
                    result="FINALIZED"
                except ValueError as exc:
                    result=str(exc)
                expected="PENDING_VALIDATION" if journal else "FINALIZED"
                replay.append(dict(symbol=s,original="ACCEPTED",replay=result,expected=expected,
                                   status="PASS" if result==expected else "FAIL"))
        cad="CADJPY|CADJPY"
        prior=load(old,cad)
        full=load(cache,cad)
        original_cad=prior[START-DAY]
        cad_new=full[START-DAY]
        for end in (START-DAY,START):
            ys=[v[3] for t,v in full.items() if t<=end]
            xs=[original_cad[3] if t==START-DAY else v[3] for t,v in full.items() if t<=end]
            strategy.append(impact("CADJPY_28",end,xs,ys,fx("CADJPY")))
        tick=np.load(w/"CADJPY28.ticks.npy")
        oldtime,detected=old.execute("SELECT ingested,observed FROM completed_d1 JOIN revisions USING(symbol,stamp) WHERE symbol=? AND stamp=?",(cad,START-DAY)).fetchone()
        cadinfo=dict(original_ingestion=utc(oldtime),detected=utc(detected),
                     matches_early_tick=bool(np.any(tick["bid"]==original_cad[3])),
                     matches_retrievals=cad_new==load(first,cad)[START-DAY]==load(repeat,cad)[START-DAY],
                     changed_fields=[k for k,a,b in zip(FIELDS,original_cad,cad_new) if a!=b])
        out.mkdir(exist_ok=True,parents=True)
        for name,rows in (("revision_summary",summary),("revision_timing",timing),
                          ("strategy_impact",strategy),("snapshot_replay",replay)):
            publish(out,name,rows)
        result=dict(window=window,cad=cadinfo,counts={k:sum(a[k+"_abs"]>0 for a in summary) for k in FIELDS})
        (out/"forensics.json").write_text(json.dumps(result,indent=2)+"\n")
        (w/"private_differences.json").write_text(json.dumps(private))
        print(result)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("private",type=Path)
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    analyze(args.private,args.out)

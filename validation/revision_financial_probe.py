"""Disposable paired runs of frozen Strategy C. No market or live account inputs."""
from contextlib import closing
import csv
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"scripts"),str(ROOT/"src")]
from scripts.exercise_paper_runtime import seed,frame,CORE
from qtrading.paper.runtime.engine import initialize,Runtime,LAB
from qtrading.paper.runtime.report import snapshot
from scripts.check_paper_account import verify


def run(path, mode):
    initialize(path,seed(CORE),"synthetic",synthetic=True)
    with closing(Runtime(path)) as rt:
        for i in range(600,623):
            op,end=frame(i)
            if mode=="reference_and_range":
                for k in op["references"]:
                    op["references"][k]*=1.001
                    end["closes"][k]["high"]*=1.1
                    end["closes"][k]["low"]*=.9
            if mode=="closing_spread" and i==601:
                for bar in end["closes"].values():
                    bar["ask"]*=1.001
            if mode=="entry_ask" and i==601:
                for quotes in op["ticks"].values():
                    quotes[-1]["ask"]*=1.001
            if mode=="exit_bid" and i==621:
                for quotes in op["ticks"].values():
                    quotes[-1]["bid"]*=.999
            if mode=="signal_close" and i==600:
                bar=end["closes"]["EURUSD"]
                step=bar["bid"]*.05
                bar.update(bid=bar["bid"]-step,ask=bar["ask"]-step,low=bar["low"]*.9)
            rt.opening(**op)
            rt.completed(**end)
            if i==601:
                early=snapshot(path)
    result=snapshot(path)
    ver=verify(path,LAB)
    row=early["daily"][-1]
    if ver["status"]!="PASS" or ver["max_error_usd"]>1e-6:
        raise ValueError("independent reconciliation failed")
    quantities={p["symbol"]:p["quantity"] for p in early["positions"]}
    return dict(scenario=mode,positions=len(early["positions"]),
                eurusd_qty=quantities.get("EURUSD",0),usdjpy_qty=quantities.get("USDJPY",0),
                marked_equity=row["equity_usd"],gross=row["gross_exposure_usd"],
                cash=row["cash_usd"],final_equity=ver["ending_equity_usd"],
                final_realized=result["daily"][-1]["realized_pnl_usd"],fills=ver["fills"],
                max_error=ver["max_error_usd"],verification=ver["status"])


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ["control","reference_and_range","closing_spread","entry_ask","exit_bid","signal_close"]:
            result=run(Path(tmp)/(mode+".db"),mode)
            if mode=="control":
                writer=csv.DictWriter(sys.stdout,result.keys(),lineterminator="\n")
                writer.writeheader()
            writer.writerow(result)
            sys.stdout.flush()

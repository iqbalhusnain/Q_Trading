"""Inactive by default. Terminal diagnostics never open a trading account."""
import argparse
from pathlib import Path
import sys
import threading

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"scripts")]
from qtrading.paper.runtime.scheduler import Monitor, Mode


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=[m.value for m in Mode],default="PAPER_INACTIVE")
    p.add_argument("--root",type=Path,default=Path.home()/".qtrading"/"runtime")
    p.add_argument("--terminal")
    p.add_argument("--interval",type=float,default=60)
    p.add_argument("--watch",action="store_true")
    args=p.parse_args()
    monitor=Monitor(args.root,args.terminal,args.mode)
    stop=threading.Event()
    if args.watch:
        try:
            monitor.run(stop,args.interval)
        except KeyboardInterrupt:
            stop.set()
    else:
        result=monitor.poll()
        print(result["mode"],result["status"],result["ready"])


if __name__=="__main__":
    main()

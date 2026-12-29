"""Explicit, digest-bound decision for a separate initialization candidate."""
import argparse
from mt5_diagnostics import closing, open_cache, Path
from qtrading.paper.market_data.market_cache import load
from qtrading.paper.market_data.readiness import record, digest


def approve(path, symbol, expected, reason):
    if not path.is_file():
        raise FileNotFoundError(path)
    key = symbol+"|"+symbol
    with closing(open_cache(path)) as cache:
        bars = load(cache,key)
        if not bars or digest(bars) != expected:
            raise ValueError("candidate does not match approval")
        if cache.execute("SELECT 1 FROM revisions WHERE symbol=?", (key,)).fetchone():
            raise ValueError("candidate itself has unresolved changes")
        record(cache,key,bars,reason,expected)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("candidate",type=Path)
    p.add_argument("symbol")
    p.add_argument("--approve-digest", required=True)
    p.add_argument("--reason", required=True)
    args = p.parse_args()
    approve(args.candidate,args.symbol,args.approve_digest,args.reason)

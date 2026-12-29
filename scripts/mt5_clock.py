"""Private repeated timing samples. No prices or terminal identifiers."""
import json
import time
from mt5_diagnostics import Adapter, POINTS, Path, sys, closing


def collect(path, terminal):
    with closing(Adapter()) as api, path.open("x") as f:
        if not api.connect(terminal):
            raise ConnectionError
        for i in range(37):
            for name in POINTS:
                row, reason = api.sample(name, 300)
                for field in ("bid","ask","spread"):
                    row.pop(field, None)
                print(json.dumps(dict(symbol=name, reason=reason, **row)), file=f)
            f.flush()
            if i < 36:
                time.sleep(5)


if __name__ == "__main__":
    collect(Path(sys.argv[1]), sys.argv[2])


def summarize(path):
    from collections import Counter
    import numpy as np
    from mt5_revisions import write
    data = [json.loads(line) for line in path.read_text().splitlines()]
    rows = []
    for name in POINTS:
        group = [r for r in data if r["symbol"]==name]
        counts = Counter(r["reason"] for r in group)
        source = [r for r in group if "offset_ms" in r]
        values = [r["offset_ms"] for r in source]
        minimum, median, p95, maximum = np.percentile(values,[0,50,95,100]) if values else [None]*4
        rows.append(dict(symbol=name, samples=len(group), start_utc=group[0]["request_utc"],
                         end_utc=group[-1]["ingestion_utc"], distinct_ticks=len({r["source_utc"] for r in source}),
                         min_ms=minimum, median_ms=median,p95_ms=p95,max_ms=maximum,
                         latency_p95_ms=np.percentile([r["latency_ms"] for r in group],95),
                         **{k:counts[k] for k in ("READY","FUTURE_QUOTE","STALE_QUOTE",
                             "MISSING_TICK","INVALID_QUOTE","MARKET_CLOSED")}))
    write("clock_diagnostics.csv",rows)

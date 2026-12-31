"""Read-only journal and minute checks for production and replay."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
import re


def incidents(paths, zone, start, end):
    """Report missed connections without publishing raw terminal log lines."""
    if start >= end or start.tzinfo is None or end.tzinfo is None:
        raise ValueError("explicit increasing UTC interval required")
    expected = start.astimezone(zone).date()
    last = end.astimezone(zone).date()
    events = []
    for path in paths:
        if path.stem != expected.strftime("%Y%m%d"):
            raise ValueError("unordered or missing journal day")
        expected += timedelta(days=1)
        text = path.read_text(encoding="utf-16-le")
        if not re.search(r"\d\d:\d\d:\d\d\.\d+", text):
            raise ValueError("unrecognized terminal log")
        for line in text.splitlines():
            match = re.search(r"(\d\d:\d\d:\d\d\.\d+).*?\bNetwork\b.*?"
                              r"(connection .*?lost|terminal synchronized)", line, re.I)
            if not match:
                continue
            dt = datetime.strptime(path.stem+match[1], "%Y%m%d%H:%M:%S.%f")
            when = dt.replace(tzinfo=zone).astimezone(timezone.utc)
            if start <= when < end:
                events.append((when, "LOSS" if match[2].lower().endswith("lost") else "SYNC"))
    if expected != last+timedelta(days=1):
        raise ValueError("incomplete journal date range")
    if events != sorted(events, key=lambda x:x[0]):
        raise ValueError("clock or journal ordering")
    return events


def minute_check(start, ticks, minute, point, *, display_grid=False):
    """Isolated cross-check of one *closed* minute. Never infer a missing bar.

    Raw tick counts are reported separately. They need not use the broker's
    bar-volume convention. Optional secondary display check follows the
    existing review_3f4.corroborate representation check. Never approve data.
    """
    point = Decimal(str(point))
    if start % 60 or not point.is_finite() or point <= 0:
        raise ValueError("invalid interval or grid")
    def units(value):
        raw = Decimal(str(value))/point
        if display_grid and raw.is_finite():
            exact = raw.to_integral_value()
            if abs(float(value)-float(exact*point)) <= math.ulp(float(value)):
                return exact
        return raw
    if minute is None or not len(ticks):
        return ["NO_EVIDENCE"]
    if int(minute["time"]) != start or minute["tick_volume"] <= 0:
        return ["INVALID_MINUTE"]
    bids, spreads = [], []
    previous = start*1000
    for tick in ticks:
        now = int(tick["time_msc"])
        if not previous <= now < (start+60)*1000:
            return ["INVALID_TIME"]
        previous = now
        bid, ask = (units(tick[k]) for k in ("bid","ask"))
        if (not all(v.is_finite() and v == v.to_integral_value() for v in (bid,ask))
                or not 0 < bid <= ask or tick["bid"] > tick["ask"]):
            return ["INVALID_QUOTE"]
        bids.append(bid)
        spreads.append(ask-bid)
    observed = [bids[0],max(bids),min(bids),bids[-1],min(spreads)]
    recorded = [units(minute[k]) for k in ("open","high","low","close")]
    recorded.append(Decimal(str(minute["spread"])))
    issues = [key for key,a,b in zip(("OPEN","HIGH","LOW","CLOSE","SPREAD"),observed,recorded) if a!=b]
    if len(ticks) != minute["tick_volume"]:
        issues.append("COUNT_DIFFERENCE")
    return issues

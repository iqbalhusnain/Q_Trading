"""Session witnesses, independent FX observations and explicit revision decisions."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import time

from .market_cache import date

# EXNESS holiday trading hours, revised 2026-12-25. Only this audited D1 feed.
CLOSED = {"2026-12-25"}


def feed_session_check(bars, opening, observed, symbol, verified_feed):
    """Scope the published Jan 1 closure to the receipt-bound initialization feed."""
    closures = CLOSED
    if verified_feed and opening:
        # Exness holiday trading hours, 30 Dec 2026 to 4 Jan 2027 (UTC).
        # A holiday never substitutes for a D1 successor or a current quote.
        hour = 23 if symbol in {"XAUUSD", "XAGUSD"} else 22
        reopen = datetime(2027, 1, 3, hour, 5, tzinfo=timezone.utc).timestamp()
        if (observed >= reopen and "2027-01-03" <= str(date(opening)) <= "2027-01-08"
                and any(str(date(t)) == "2026-12-31" for t in reversed(bars))):
            closures = CLOSED | {"2027-01-01"}
    return session_check(bars, opening, observed, closures)


def session_check(bars, opening, now, closures=()):
    if not bars or not opening or not max(bars) < opening <= now:
        return "NO_VALID_SUCCESSOR"
    if now-opening > 36*3600:
        return "STALE_OPENING"
    # Use instrument-local opening cadence. Shift to nearest local D1 slot
    # relative to the latest opening, allowing a 23/25 hour DST transition.
    slots = [round((opening-t)/86400) for t in bars]
    if len(set(slots)) != len(slots) or min(slots) < 1:
        return "DUPLICATE_SESSION"
    history = Counter(n % 7 for n in slots if 7 < n <= 91)
    expected = {d for d,n in history.items() if n >= 9}
    if now-opening >= 86400 and 6 in expected and str(date(opening)+timedelta(days=1)) not in closures:
        return "ROLLOVER_UNCONFIRMED"
    if not expected:
        return "INSUFFICIENT_CALENDAR"
    present = set(slots)
    missing = [str(date(opening)-timedelta(days=i)) for i in range(1,8)
               if i % 7 in expected and i not in present]
    unknown = sorted(set(missing)-set(closures))
    return "MISSING:" + ",".join(unknown) if unknown else "COMPLETE"


def conversion(row, sources):
    q = row["symbol"][3:]
    if q == "USD":
        return dict(fx_source="USD", direction="identity", decision_fx="OK", mark_fx="OK")
    name = "USD"+q if "USD"+q in sources else q+"USD"
    src = sources.get(name, {})
    direction = "inverse" if name.startswith("USD") else "direct"
    result = dict(fx_source=name, direction=direction)
    reason = src.get("session_check","NO_OBSERVATION")
    if not src.get("compatible"):
        reason = "NO_COMPATIBLE_SOURCE"
    elif src.get("revisions") or src.get("revision_block") or src.get("revision") == "REVIEW_REQUIRED":
        reason = "DISPUTED_SOURCE"
    elif reason == "COMPLETE":
        price = src.get("_close",0)
        if not math.isfinite(price) or price <= 0:
            reason = "INVALID_CLOSE"
        else:
            rate = 1/price if direction == "inverse" else price
            result.update(fx_date=src["last"], _rate=rate)
            # The opening of the next source session confirms its prior close.
            decision = (src["last"] < row.get("opening","") and
                        src["opening_ts"] <= row.get("opening_ts",0))
            return dict(result, decision_fx="OK" if decision else "NOT_PRIOR",
                        mark_fx="OK" if src["last"] == row.get("last") else "NO_SAME_DATE")
    return dict(result, decision_fx=reason, mark_fx=reason)


def digest(bars):
    return hashlib.sha256(json.dumps(sorted(bars.items()),allow_nan=False).encode()).hexdigest()


def decision(cache, key, bars):
    row = cache.execute("SELECT digest FROM decisions WHERE symbol=? ORDER BY version DESC LIMIT 1",
                        (key,)).fetchone()
    if not row:
        return "UNDISPUTED"
    token, _, cutoff = row[0].partition(":")
    if token == "pending" or not cutoff:
        return "REVIEW_REQUIRED"
    prefix = {t:v for t,v in bars.items() if t <= int(cutoff)}
    return "APPROVED" if token == digest(prefix) else "REVIEW_REQUIRED"


def record(cache, key, bars, reason, approval=None):
    """Bind an operator decision to the exact candidate. Never edit a prior version."""
    token = digest(bars)
    if not reason.strip() or (approval is not None and approval != token):
        raise ValueError("reason and matching digest required")
    with cache:
        cache.execute("BEGIN IMMEDIATE")
        last = cache.execute("SELECT version,digest FROM decisions WHERE symbol=? ORDER BY version DESC LIMIT 1",
                             (key,)).fetchone()
        approved = token+":"+str(max(bars))
        if last and last[1] == approved:
            return
        if last and last[1] == "pending:"+token and not approval:
            return
        if approval and (not last or last[1] != "pending:"+token):
            raise ValueError("not a pending candidate")
        cache.execute("INSERT INTO decisions VALUES (?,?,?,?,?)",
                      (key, last[0]+1 if last else 1, approved if approval else "pending:"+token, reason, time.time()))

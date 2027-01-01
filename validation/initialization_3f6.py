"""Guarded one-time feed publication. No trading account creation or approval."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from validation import group_review
from qtrading.paper.market_data import receipts
from qtrading.paper.market_data.market_cache import load, last_check
from qtrading.paper.market_data.readiness import decision
from qtrading.paper.recovery import writer
from scripts.run_backtest import POINTS
from validation.overnight_minute_check import START, END

require = receipts.require


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def connect(path, mode="ro"):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=0)


def integrity(db):
    require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
            not db.execute("PRAGMA foreign_key_check").fetchall(), "database integrity")


def verify_candidate(db, items):
    integrity(db)
    require(group_review.saved(items, "OPERATOR") == set(range(1, 29)), "missing decisions")
    require(receipts.verify_links(db, (items[0]["company"], items[0]["server"])), "missing links")
    for table in ("revisions", "feed_conflicts"):
        require(not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(), "unresolved conflict")
    keys = {s+"|"+s for s in POINTS}
    for table in ("sessions", "completed_d1", "feed_cursor"):
        require({k for k, in db.execute(f"SELECT DISTINCT symbol FROM {table}")} == keys, "coverage")
    for k in keys:
        bars = load(db,k)
        require(max(bars) == START and last_check(db,k) == ("FINALIZED", START, END),
                "unexpected session or pending candle")
        require(db.execute("SELECT opening FROM sessions WHERE symbol=?", (k,)).fetchone() == (END,),
                "missing successor")
        state = decision(db,k,bars)
        require(state != "REVIEW_REQUIRED", "pending decision")
        if any(i["symbol"] == k[:6] for i in items):
            require(state == "APPROVED", "missing prefix")


def verify_delta(old, new, items):
    """Only reviewed differences, one additional completed day per instrument."""
    require(set(old.execute("SELECT * FROM decisions")) <= set(new.execute("SELECT * FROM decisions")),
            "previous decisions lost")
    for s in POINTS:
        k = s+"|"+s
        before, after = load(old,k), load(new,k)
        require(set(after) == set(before) | {START} and START not in before, "unexpected dates")
        for t, value in before.items():
            if after[t] != value:
                require(any(i["symbol"] == s and i["stamp"] == t and i["original"] == value
                            and i["replacement"] == after[t] for i in items), "unapproved difference")


def _publish(root, original, original_hash, staged, staged_hash, validate):
    """Compare and swap under the dashboard, monitor and activation process locks."""
    live = root/"feed.sqlite"
    with writer(root/"console"), writer(root/"monitor"), writer(root/"activation"):
        require(not any(root.glob("paper.db*")) and not any(root.glob("initialization-*.db")),
                "account or unfinished activation exists")
        require(live.is_file() and not live.is_symlink(), "unexpected live file")
        require(fingerprint(original) == original_hash and fingerprint(staged) == staged_hash,
                "snapshot changed")
        # No WAL may be detached or transplanted by replacing the main file.
        with closing(connect(live,"rw")) as current, closing(connect(original)) as prior:
            integrity(current)
            integrity(prior)
            require(list(current.iterdump()) == list(prior.iterdump()), "feed changed since backup")
            require(current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0, "busy WAL")
        with tempfile.TemporaryDirectory(dir=root, prefix="feed-publish-") as tmp:
            candidate = Path(tmp)/"feed.sqlite"
            with closing(connect(staged)) as source, closing(sqlite3.connect(candidate)) as output:
                source.backup(output)
                require(output.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete", "journal")
            with closing(connect(candidate)) as check, closing(connect(original)) as prior:
                integrity(check)
                validate(prior, check)
            with candidate.open("r+b") as file:
                os.fsync(file.fileno())
            expected = fingerprint(candidate)
            for path in (live, candidate):
                require(not any(Path(str(path)+s).exists() for s in ("-wal","-shm","-journal")),
                        "open database or hot journal")
            os.replace(candidate, live)
            require(fingerprint(live) == expected, "publication verification failed")
            return expected


def publish(root, original, original_hash, staged, staged_hash):
    items = group_review.review.inventory()
    def validate(prior, candidate):
        verify_candidate(candidate, items)
        verify_delta(prior, candidate, items)
    return _publish(root, original, original_hash, staged, staged_hash, validate)

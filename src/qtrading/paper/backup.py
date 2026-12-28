"""Publish self-contained online SQLite snapshots on a local filesystem."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import uuid

from .recovery import check_file, validate, require, writer


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def snapshot(source, target, progress=None):
    check_file(source)
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst, pages=16, progress=progress)
            dst.execute("PRAGMA journal_mode=DELETE")
    with target.open("rb+") as f:
        os.fsync(f.fileno())


def verify_backup(folder, run):
    require(folder.is_dir() and not folder.is_symlink() and
            {p.name for p in folder.iterdir()} == {"account.db", "manifest.json"},
            "incomplete or unexpected backup files")
    db = folder / "account.db"
    manifest = folder / "manifest.json"
    require(not db.is_symlink() and not manifest.is_symlink(), "unexpected link")
    data = json.loads(manifest.read_text())
    require(folder.name == "paper-" + data["utc"] + "-" + uuid.UUID(data["id"]).hex,
            "backup identity mismatch")
    require(data["sha256"] == checksum(db), "backup checksum mismatch")
    require(data["account"] == validate(db, run), "backup metadata mismatch")
    return data


def retain(root, run, limits):
    require(len(limits) == 3 and all(n >= 0 for n in limits), "invalid retention")
    seen = [set(), set(), set()]
    first = True
    for folder in sorted(root.glob("paper-*"), reverse=True):
        try:
            info = verify_backup(folder, run)
            stamp = datetime.strptime(info["utc"], "%Y%m%dT%H%M%S%fZ")
        except (ValueError, OSError, KeyError, TypeError):
            continue
        keep = first
        first = False
        for bucket, n, fmt in zip(seen, limits, ("%Y-%m-%d", "%G-%V", "%Y-%m")):
            key = stamp.strftime(fmt)
            if key not in bucket and len(bucket) < n:
                bucket.add(key)
                keep = True
        if not keep:
            (folder / "manifest.json").unlink()
            (folder / "account.db").unlink()
            folder.rmdir()


def backup(source, root, run, limits=(7, 4, 3), progress=None):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with writer(root / "publication"):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        key = uuid.uuid4().hex
        staging = root / (".partial-" + key)
        staging.mkdir()
        target = staging / "account.db"
        snapshot(Path(source), target, progress)
        info = dict(id=key, utc=stamp, sha256=checksum(target), account=validate(target, run))
        with (staging / "manifest.json").open("x") as f:
            json.dump(info, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        final = root / f"paper-{stamp}-{key}"
        staging.rename(final)
        retain(root, run, limits)
        return final


def restore(folder, destination, run):
    folder = Path(folder)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with writer(folder.parent / "publication"), writer(destination):
        require(not any(Path(str(destination) + ext).exists() for ext in ("", "-wal", "-shm", "-journal")),
                "restore requires unused destination")
        info = verify_backup(folder, run)
        temp = destination.with_name(".restore-" + uuid.uuid4().hex)
        snapshot(folder / "account.db", temp)
        require(validate(temp, run) == info["account"], "restore verification failed")
        os.link(temp, destination)
        temp.unlink()
    return destination

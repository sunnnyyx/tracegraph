"""Consistent SQLite snapshots and non-overwriting workspace restore."""
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .store import SCHEMA_VERSION

BACKUP_FORMAT = 1
COPY_TIMEOUT = 60


def require_empty(path):
    for suffix in ("", "-wal", "-shm", "-journal"):
        if os.path.lexists(str(path) + suffix):
            raise FileExistsError(f"The destination already exists or has SQLite sidecars: {path}")


def verify_integrity(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("The SQLite integrity check failed.")
    if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("The database has invalid foreign keys.")


def verify_database(db):
    if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
        raise ValueError("The database schema is incompatible with this TraceGraph release.")
    verify_integrity(db)
    db.execute("INSERT INTO passages(passages) VALUES ('integrity-check')")


def copy_database(source, destination, prepare, *, verify=verify_database):
    require_empty(destination)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    readonly = source.resolve().as_uri() + "?mode=ro"
    deadline = time.monotonic() + COPY_TIMEOUT

    def check_timeout(_status, _remaining, _pages):
        if time.monotonic() >= deadline:
            raise TimeoutError("SQLite did not finish copying within 60 seconds.")

    with tempfile.TemporaryDirectory(prefix=".tracegraph-copy-", dir=destination.parent) as temp:
        staged = Path(temp) / "snapshot.sqlite3"
        staged.touch(mode=0o600)
        with closing(sqlite3.connect(readonly, uri=True, timeout=5)) as current:
            with closing(sqlite3.connect(staged)) as snapshot:
                current.backup(snapshot, pages=256, progress=check_timeout, sleep=0.1)
                snapshot.execute("PRAGMA journal_mode = DELETE")
                with snapshot:
                    verify(snapshot)
                    prepare(snapshot)
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())
        require_empty(destination)
        os.link(staged, destination)


def backup_workspace(store, destination):
    def mark(snapshot):
        snapshot.execute("CREATE TABLE tracegraph_backup (workspace TEXT NOT NULL, format INTEGER NOT NULL)")
        snapshot.execute("INSERT INTO tracegraph_backup VALUES (?,?)", (store.workspace, BACKUP_FORMAT))

    copy_database(store.path, destination, mark)


def restore_workspace(store, source):
    def unmark(snapshot):
        table = snapshot.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'tracegraph_backup' AND type = 'table'"
        ).fetchone()
        if not table:
            raise ValueError("The file is missing TraceGraph backup metadata.")
        records = snapshot.execute("SELECT workspace, format FROM tracegraph_backup").fetchall()
        if records != [(store.workspace, BACKUP_FORMAT)]:
            raise ValueError("The backup workspace or format does not match the requested restore.")
        snapshot.execute("DROP TABLE tracegraph_backup")

    copy_database(source, store.path, unmark)


def copy_accounts(source, destination):
    def discard_sessions(db):
        db.execute("SELECT name, workspace, salt, password_hash FROM users LIMIT 0")
        db.execute("DELETE FROM sessions")

    copy_database(source, destination, discard_sessions, verify=verify_integrity)


def rotate_backups(store, directory: Path, keep: int) -> Path:
    if not 1 <= keep <= 365:
        raise ValueError("Backup retention must be between 1 and 365 snapshots.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    snapshot = directory / f"{store.workspace}--{stamp}.backup"
    backup_workspace(store, snapshot)
    name = re.compile(re.escape(store.workspace) + r"--[0-9]{8}T[0-9]{12}Z\.backup")
    scheduled = sorted((entry for entry in directory.iterdir()
                        if name.fullmatch(entry.name) and entry.is_file() and not entry.is_symlink()),
                       reverse=True)
    for expired in scheduled[keep:]:
        expired.unlink(missing_ok=True)
    return snapshot

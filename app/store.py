"""Workspace-isolated SQLite stores and shared validation."""
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SOURCE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,95}")
SCHEMA_VERSION = 1
MAX_UPLOAD = 2 * 1024 * 1024
MAX_DOCUMENTS = 200
MAX_VERSIONS = 400
MAX_CHUNKS = 4000
CONFIG_VERSION = "local-v1"
MODES = ("keyword", "vector", "hybrid", "graph")
RETRIEVAL_MODES = (*MODES, "semantic")


class Problem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (TypeError, ValueError, OverflowError):
        raise Problem(422, "invalid_time", "Use an ISO 8601 timestamp with a time zone.") from None


def stable_id(*parts):
    return uuid.uuid5(uuid.NAMESPACE_URL, "tracegraph/v1/" + "/".join(map(str, parts))).hex


def new_id():
    return uuid.uuid4().hex


class Store:
    def __init__(self, root, workspace, *, personal=False):
        if not IDENTIFIER.fullmatch(workspace):
            raise Problem(404, "not_found", "Workspace not found.")
        self.workspace = workspace
        self.personal = personal
        self.path = Path(root) / f"{workspace}.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def migrate(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                migration = Path(__file__).parent / "migrations" / "001_initial.sql"
                statement = ""
                for line in migration.read_text().splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete migration statement")
            elif version != SCHEMA_VERSION:
                raise RuntimeError("Unsupported database schema version")
            db.commit()
        finally:
            db.close()


def data_dir():
    return Path(os.getenv("TRACEGRAPH_DATA", ".state"))


def chunk_chars():
    try:
        width = int(os.getenv("TRACEGRAPH_CHUNK_CHARS", "720"))
        if 320 <= width <= 1200:
            return width
    except ValueError:
        pass
    raise RuntimeError("TRACEGRAPH_CHUNK_CHARS must be an integer from 320 to 1200.")


def require(row):
    if row is None:
        raise Problem(404, "not_found", "Resource not found.")
    return row

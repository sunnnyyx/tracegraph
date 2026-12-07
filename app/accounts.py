"""Local password accounts and revocable, opaque browser sessions."""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from .auth import Actor, digest
from .store import Problem, Store, new_id

COOKIE = "tracegraph_session"
SESSION_SECONDS = 7 * 24 * 60 * 60
USERNAME = re.compile(r"[a-z0-9][a-z0-9_-]{2,31}")
PASSWORD_SLOTS = BoundedSemaphore(1)
DUMMY_SALT = secrets.token_bytes(16)


def account_origin():
    origin = os.getenv("TRACEGRAPH_ACCOUNT_ORIGIN", "")
    if origin:
        parsed = urlsplit(origin)
        if (origin != f"{parsed.scheme}://{parsed.netloc}" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or (parsed.scheme != "https" and not (
                    parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                ))):
            raise RuntimeError("TRACEGRAPH_ACCOUNT_ORIGIN must be the application's exact HTTPS origin.")
    return origin


def password_hash(password, salt):
    if not PASSWORD_SLOTS.acquire(blocking=False):
        raise Problem(429, "auth_busy", "Sign-in is busy. Try again shortly.")
    try:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    finally:
        PASSWORD_SLOTS.release()


class Accounts:
    def __init__(self, root: Path):
        self.root = root
        self.path = root / ".accounts.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            with db:
                db.execute("PRAGMA foreign_keys=ON")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def migrate(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self.connection(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS users (
                name TEXT PRIMARY KEY, workspace TEXT UNIQUE NOT NULL,
                salt BLOB NOT NULL, password_hash BLOB NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                token_hash BLOB PRIMARY KEY, name TEXT NOT NULL REFERENCES users(name),
                expires INTEGER NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS sessions_owner ON sessions(name, expires)")

    def stores(self):
        with self.connection() as db:
            return {workspace: Store(self.root, workspace, personal=True)
                    for (workspace,) in db.execute("SELECT workspace FROM users")}

    def signup(self, name, password, *, capacity, reserved):
        if not USERNAME.fullmatch(name):
            raise Problem(422, "invalid_username", "Use 3–32 lowercase letters, numbers, hyphens, or underscores.")
        if not 12 <= len(password) <= 128 or not password.strip():
            raise Problem(422, "invalid_password", "Use a password of 12–128 characters.")
        salt = secrets.token_bytes(16)
        hashed = password_hash(password, salt)
        with self.connection(write=True) as db:
            if db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                raise Problem(409, "username_in_use", "This username is unavailable.")
            if db.execute("SELECT count(*) FROM users").fetchone()[0] >= capacity:
                raise Problem(409, "signup_capacity", "Free workspace capacity has been reached.")
            store = Store(self.root, "user-" + new_id(), personal=True)
            while store.workspace in reserved or store.path.exists():
                store = Store(self.root, "user-" + new_id(), personal=True)
            store.migrate()
            db.execute("INSERT INTO users VALUES(?,?,?,?)", (name, store.workspace, salt, hashed))
        return store

    def login(self, name, password):
        with self.connection() as db:
            row = db.execute("SELECT salt, password_hash FROM users WHERE name=?", (name,)).fetchone()
        salt, expected = row if row else (DUMMY_SALT, bytes(64))
        if not hmac.compare_digest(password_hash(password, salt), expected) or row is None:
            raise Problem(401, "invalid_login", "Username or password is incorrect.")
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connection(write=True) as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute("""DELETE FROM sessions WHERE token_hash IN (
                SELECT token_hash FROM sessions WHERE name=? ORDER BY rowid DESC LIMIT -1 OFFSET 4
            )""", (name,))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), name, now + SESSION_SECONDS))
        return token

    def authenticate(self, token):
        if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            with self.connection() as db:
                row = db.execute("""SELECT u.name, u.workspace FROM users u
                    JOIN sessions s ON s.name=u.name WHERE s.token_hash=? AND s.expires>?""",
                    (digest(token), int(time.time()))).fetchone()
            if row:
                return Actor(row[0], row[1], "admin", b"", personal=True)
        raise Problem(401, "unauthenticated", "Sign in to open your workspace.")

    def logout(self, token):
        if token and len(token) == 43:
            with self.connection(write=True) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))

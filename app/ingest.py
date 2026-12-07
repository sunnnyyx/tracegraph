"""Durable upload queue and atomic passage, embedding, and graph indexing."""
import hashlib
import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

from .store import (IDENTIFIER, MAX_CHUNKS, MAX_DOCUMENTS, MAX_UPLOAD, MAX_VERSIONS,
                    SOURCE, Problem, new_id, now, require, stable_id, timestamp)
from .text import facts, passages, vector

FORMATS = {
    ".md": {"text/markdown", "text/plain", "application/octet-stream"},
    ".txt": {"text/plain", "application/octet-stream"},
    ".pdf": {"application/pdf", "application/octet-stream"},
}
LOG = logging.getLogger("tracegraph.worker")
MAX_ATTEMPTS = 3
LEASE_SECONDS = 60


def upload(store, *, source, title, service, effective_at, filename, mime, raw, synthetic=False):
    if not SOURCE.fullmatch(source) or not IDENTIFIER.fullmatch(service) or not title.strip() or len(title) > 160:
        raise Problem(422, "invalid_metadata", "Supply a valid source key, service, and title.")
    effective_at = timestamp(effective_at)
    kind = Path(filename).suffix.lower()
    if kind not in FORMATS or mime.split(";")[0].strip().lower() not in FORMATS[kind]:
        raise Problem(415, "unsupported_type", "Use Markdown, plain text, or PDF with a matching MIME type.")
    if not raw or len(raw) > MAX_UPLOAD:
        raise Problem(413, "upload_size", "Provide a nonempty file of up to 2 MiB.")
    if kind == ".pdf" and not raw.startswith(b"%PDF-"):
        raise Problem(415, "invalid_pdf", "The file does not have a PDF signature.")
    if kind != ".pdf":
        if raw.startswith(b"%PDF-") or b"\x00" in raw:
            raise Problem(415, "invalid_text", "Provide UTF-8 text.")
        try:
            raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Problem(415, "invalid_text", "Provide UTF-8 text.") from None
    digest = hashlib.sha256(raw).hexdigest()
    doc_id = stable_id(store.workspace, source)
    version_id = stable_id(doc_id, effective_at, digest)
    job_id = stable_id(version_id, "index")
    with store.connection(write=True) as db:
        previous = db.execute(
            "SELECT * FROM versions WHERE doc_id=? AND effective_at=?", (doc_id, effective_at)
        ).fetchone()
        if previous:
            supplied = (digest, title, service, kind, int(synthetic))
            if tuple(previous[key] for key in ("digest", "title", "service", "kind", "synthetic")) != supplied:
                raise Problem(409, "version_conflict", "This source already has a different version at that effective time.")
            return dict(document_id=doc_id, version_id=version_id, job_id=job_id, duplicate=True)
        version_limit = 10 if store.personal else MAX_VERSIONS
        if db.execute("SELECT count(*) FROM versions").fetchone()[0] >= version_limit:
            raise Problem(409, "workspace_capacity", "The workspace version limit has been reached.")
        if store.personal and db.execute("SELECT coalesce(sum(length(artifact)), 0) FROM versions").fetchone()[0] + len(raw) > 5 * 1024**2:
            raise Problem(409, "workspace_capacity", "The personal workspace has reached its 5 MiB upload limit.")
        if not db.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
            if db.execute("SELECT count(*) FROM documents").fetchone()[0] >= MAX_DOCUMENTS:
                raise Problem(409, "workspace_capacity", "The workspace document limit has been reached.")
            db.execute("INSERT INTO documents VALUES(?,?,?)", (doc_id, source, now()))
        db.execute(
            "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?,?)",
            (version_id, doc_id, title, service, effective_at, now(), digest, kind, int(synthetic), raw),
        )
        db.execute(
            "INSERT INTO jobs(id,version_id,status,due,updated_at) VALUES(?,?,'queued',?,?)",
            (job_id, version_id, time.time(), now()),
        )
    return dict(document_id=doc_id, version_id=version_id, job_id=job_id, duplicate=False)


def extract_pages(kind, raw):
    if kind != ".pdf":
        return [(None, raw.decode("utf-8-sig"))]
    try:
        parsed = subprocess.run(
            [sys.executable, "-m", "app.pdf_parser"], input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=True,
            env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
        response = json.loads(parsed.stdout)
        if "error" in response:
            raise Problem(422, "invalid_pdf", response["error"])
        return response["pages"]
    except subprocess.TimeoutExpired:
        raise Problem(422, "pdf_timeout", "PDF text extraction exceeded 15 seconds.") from None
    except (subprocess.CalledProcessError, ValueError, KeyError):
        raise Problem(422, "invalid_pdf", "PDF text extraction failed.") from None


def prepare(version_id, kind, raw, chunk_chars):
    chunks = []
    relations: list[tuple[str, str, str, str, str, int]] = []
    for ordinal, passage in enumerate(passages(extract_pages(kind, raw), markdown=kind == ".md", target=chunk_chars)):
        if ordinal >= 240:
            raise Problem(422, "chunk_limit", "The document exceeds the passage limit.")
        chunk_id = stable_id(version_id, ordinal)
        chunks.append((
            chunk_id, version_id, ordinal, passage.text, passage.page, passage.first_line,
            passage.last_line, passage.start, passage.end, passage.heading,
            (len(passage.text) + 3) // 4, json.dumps(vector(passage.text)),
        ))
        relations.extend((chunk_id, *fact) for fact in facts(passage))
    if not chunks:
        raise Problem(422, "empty_document", "No indexable text was extracted.")
    return chunks, relations


def perform_one(store, *, chunk_chars=720):
    current = time.time()
    token = new_id()
    with store.connection(write=True) as db:
        db.execute(
            """UPDATE jobs SET status='failed', lease=NULL, error='Worker lease expired.', updated_at=?
               WHERE status='processing' AND due<=? AND attempts>=?""",
            (now(), current, MAX_ATTEMPTS),
        )
        job = db.execute(
            """SELECT j.id, j.version_id, j.attempts, v.kind, v.artifact FROM jobs j
               JOIN versions v ON v.id=j.version_id
               WHERE j.status IN ('queued','partial','processing') AND due<=? AND attempts<?
               ORDER BY due, j.id LIMIT 1""",
            (current, MAX_ATTEMPTS),
        ).fetchone()
        if not job:
            return False
        db.execute(
            """UPDATE jobs SET status='processing', attempts=attempts+1, lease=?, due=?,
               error=NULL, updated_at=? WHERE id=?""",
            (token, current + LEASE_SECONDS, now(), job["id"]),
        )
    try:
        chunks, relations = prepare(job["version_id"], job["kind"], job["artifact"], chunk_chars)
        with store.connection(write=True) as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=? AND lease=?", (job["id"], token)).fetchone():
                return True
            if db.execute("SELECT count(*) FROM chunks").fetchone()[0] + len(chunks) > (800 if store.personal else MAX_CHUNKS):
                raise Problem(409, "workspace_capacity", "The workspace passage limit has been reached.")
            db.executemany("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", chunks)
            db.executemany("INSERT INTO passages VALUES(?,?)", [(row[0], row[3]) for row in chunks])
            db.executemany("INSERT INTO relations VALUES(?,?,?,?,?,?)", relations)
            db.execute(
                "UPDATE jobs SET status='complete', lease=NULL, updated_at=? WHERE id=?",
                (now(), job["id"]),
            )
        LOG.info("event=ingestion_complete job=%s workspace=%s chunks=%d relations=%d", job["id"], store.workspace, len(chunks), len(relations))
    except Exception as error:
        retry = not isinstance(error, Problem) and job["attempts"] + 1 < MAX_ATTEMPTS
        message = str(error) if isinstance(error, Problem) else "Indexing failed. Check worker availability and storage."
        with store.connection(write=True) as db:
            db.execute(
                "UPDATE jobs SET status=?, error=?, due=?, lease=NULL, updated_at=? WHERE id=? AND lease=?",
                ("partial" if retry else "failed", message, time.time() + 2 ** (job["attempts"] + 1), now(), job["id"], token),
            )
        LOG.warning("event=ingestion_failure job=%s workspace=%s retry=%s type=%s", job["id"], store.workspace, retry, type(error).__name__)
    return True


def worker(stores, *, chunk_chars, stop: Event | None = None):
    heartbeat = os.getenv("TRACEGRAPH_WORKER_HEARTBEAT")
    stop = stop if stop is not None else Event()
    while not stop.is_set():
        if heartbeat:
            Path(heartbeat).touch()
        worked = False
        for store in stores():
            if stop.is_set():
                break
            try:
                worked = perform_one(store, chunk_chars=chunk_chars) or worked
            except sqlite3.Error as error:
                LOG.warning("event=worker_storage_failure workspace=%s type=%s", store.workspace, type(error).__name__)
        if not worked:
            stop.wait(0.35)


def job_status(store, job_id):
    with store.connection() as db:
        return dict(require(db.execute(
            "SELECT id, version_id, status, attempts, error, updated_at FROM jobs WHERE id=?", (job_id,)
        ).fetchone()))


VERSION_FIELDS = """v.id AS version_id, v.title, v.service, v.digest, v.effective_at,
                    v.ingested_at, v.synthetic, j.status, j.id AS job_id"""


def documents(store, document_id=None):
    with store.connection() as db:
        if document_id:
            require(db.execute("SELECT id FROM documents WHERE id=?", (document_id,)).fetchone())
            return [dict(row) for row in db.execute(
                f"""SELECT {VERSION_FIELDS} FROM versions v JOIN jobs j ON j.version_id=v.id
                    WHERE v.doc_id=? ORDER BY v.effective_at DESC""", (document_id,)
            )]
        return [dict(row) for row in db.execute(
            f"""SELECT d.id AS document_id, d.source, {VERSION_FIELDS}
                FROM documents d JOIN versions v ON v.id = (
                    SELECT id FROM versions WHERE doc_id=d.id ORDER BY effective_at DESC LIMIT 1
                ) JOIN jobs j ON j.version_id=v.id ORDER BY d.source"""
        )]


def delete_document(store, document_id):
    with store.connection(write=True) as db:
        require(db.execute("SELECT id FROM documents WHERE id=?", (document_id,)).fetchone())
        db.execute("DELETE FROM queries WHERE id IN (SELECT query_id FROM query_sources WHERE doc_id=?)", (document_id,))
        db.execute("DELETE FROM documents WHERE id=?", (document_id,))


def retry_job(store, job_id):
    with store.connection(write=True) as db:
        require(db.execute("SELECT id FROM jobs WHERE id=?", (job_id,)).fetchone())
        changed = db.execute(
            """UPDATE jobs SET status='queued', attempts=0, error=NULL, due=?, updated_at=?
               WHERE id=? AND status='failed'""", (time.time(), now(), job_id)
        ).rowcount
        if not changed:
            raise Problem(409, "not_retryable", "Only failed jobs can be retried manually.")
    return job_status(store, job_id)


def inspect_passage(store, chunk_id):
    with store.connection() as db:
        return dict(require(db.execute(
            """SELECT c.id, c.version_id, c.ordinal, c.passage, c.page, c.first_line, c.last_line,
                      c.start_offset, c.end_offset, c.heading, c.tokens, v.doc_id AS document_id,
                      v.title, v.effective_at, v.ingested_at, v.service, v.synthetic, d.source,
                      (SELECT id FROM chunks WHERE version_id=c.version_id AND ordinal=c.ordinal-1) AS previous_id,
                      (SELECT id FROM chunks WHERE version_id=c.version_id AND ordinal=c.ordinal+1) AS next_id
               FROM chunks c JOIN versions v ON v.id=c.version_id JOIN documents d ON d.id=v.doc_id
               JOIN jobs j ON j.version_id=v.id AND j.status='complete'
               WHERE c.id=?""", (chunk_id,)
        ).fetchone()))

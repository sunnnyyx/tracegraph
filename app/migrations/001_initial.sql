CREATE TABLE documents (
    id TEXT PRIMARY KEY,
    source TEXT UNIQUE NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE versions (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    title TEXT NOT NULL,
    service TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    digest TEXT NOT NULL,
    kind TEXT NOT NULL,
    synthetic INTEGER NOT NULL,
    artifact BLOB NOT NULL,
    UNIQUE(doc_id, effective_at, digest, title, service, kind, synthetic),
    UNIQUE(doc_id, effective_at)
);
CREATE INDEX versions_history ON versions(doc_id, effective_at DESC);
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    version_id TEXT UNIQUE NOT NULL REFERENCES versions ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('queued', 'processing', 'complete', 'failed', 'partial')),
    attempts INTEGER NOT NULL DEFAULT 0,
    due REAL NOT NULL,
    lease TEXT,
    error TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX jobs_queue ON jobs(status, due);
CREATE TABLE chunks (
    id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL REFERENCES versions ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    passage TEXT NOT NULL,
    page INTEGER,
    first_line INTEGER NOT NULL,
    last_line INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    heading TEXT NOT NULL,
    tokens INTEGER NOT NULL,
    embedding TEXT NOT NULL,
    UNIQUE(version_id, ordinal)
);
CREATE VIRTUAL TABLE passages USING fts5(chunk_id UNINDEXED, passage);
CREATE TRIGGER remove_passage AFTER DELETE ON chunks BEGIN
    DELETE FROM passages WHERE chunk_id = OLD.id;
END;
CREATE TABLE relations (
    chunk_id TEXT NOT NULL REFERENCES chunks ON DELETE CASCADE,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL CHECK(predicate IN ('deployment', 'dependency', 'impact', 'mitigation')),
    object TEXT NOT NULL,
    quote TEXT NOT NULL,
    line INTEGER NOT NULL,
    PRIMARY KEY (chunk_id, line)
);
CREATE INDEX relations_subject ON relations(subject);
CREATE INDEX relations_object ON relations(object);
CREATE TABLE queries (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE TABLE query_sources (
    query_id TEXT NOT NULL REFERENCES queries ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    PRIMARY KEY(query_id, doc_id)
);
CREATE INDEX query_sources_document ON query_sources(doc_id);
CREATE TABLE feedback (
    id TEXT PRIMARY KEY,
    query_id TEXT NOT NULL REFERENCES queries ON DELETE CASCADE,
    actor TEXT NOT NULL,
    label TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE evaluations (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    report TEXT NOT NULL
);
PRAGMA user_version = 1;

# Architecture and design decisions

```mermaid
flowchart LR
    Client[CLI or HTTP client] --> API[FastAPI and workspace authorization]
    API --> Queue[Durable ingestion jobs]
    Queue --> Worker[Separate worker process]
    Worker --> Parser[Parse, chunk and extract relations]
    Parser --> Store[(SQLite file per workspace)]
    API --> Retrieval[Version selection and retrieval]
    Store --> Retrieval
    Retrieval --> Answer[Extractive answer and citation validation]
    Answer --> Client
    Answer --> Store
    CLI[Evaluation CLI] --> Benchmark[Disposable synthetic workspace]
    Benchmark --> Retrieval
```

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant S as Workspace store
    participant W as Worker
    C->>A: Upload revision
    A->>S: Commit artifact, immutable version and queued job
    A-->>C: Document, version and job IDs
    W->>S: Claim job with an expiring lease
    W->>W: Parse, split passages, extract edge records and embed
    W->>S: Atomically commit indexes and completion
    C->>A: Investigate with as_of, mode and filters
    A->>S: Resolve effective versions and eligible evidence
    A->>A: Retrieve, fuse, bound context and validate citations
    A->>S: Save result and trace
    A-->>C: Cited claims, conflict or abstention
```

## Ingestion and provenance

- Source identity is the workspace and upload source key. Version identity is the source, effective instant, and SHA-256 of the artifact. A replay at the same instant with identical content and metadata returns the previous job. A different upload at the same instant returns 409. A reversion can reuse old bytes with a new effective instant.
- Uploads store original bytes and both ingestion and effective timestamps. Snapshot reads use effective time, so a late backfill can affect an already queried historical snapshot. Saved traces keep their originally resolved scope and version IDs.
- Text and Markdown require UTF-8. PDF is text-only. The worker parses PDFs in a separate process with a 15-second timeout. Limits include a 2 MiB artifact, 40 PDF pages, a 2 MiB decoded PDF content stream per page, 250,000 extracted PDF characters, and 240 passages per version.
- Blank lines and Markdown headings break passages. Oversize lines split at the character target. Offsets are zero-based, end-exclusive positions in decoded text, per page for PDF. Citation lines are one-based. The passage endpoint returns heading path and neighboring IDs derived from the ordinal.
- Phrase patterns are anchored to a full line. The grammar is implemented in `app/text.py`. These are representative records.

```text
Deployment rel-411 preceded errors in incident payments-inc101.
Incident payments-inc101 affected dependency orion-pool.
Dependency orion-pool was involved in earlier incident river-delta.
Runbook payments-recovery recommends mitigation reduce worker concurrency.
```

Each relation carries its exact line and passage. Normalized hyphenated identifiers form graph vertices. The worker rejects recognizable malformed relation lines and records a failed job. Remaining prose still contributes keyword and dense evidence when a document successfully indexes. The demo interprets deployment and runbook recommendation as single-valued report fields and reports disagreement when visible sources offer competing values.

## Retrieval and answers

- Every strategy uses the same eligible set. Keyword search uses SQLite FTS5 BM25. The vector mode compares cosine similarity over local signed feature hashes of terms and adjacent pairs. A small generic vocabulary maps “rollout” and “release” to “deployment” for vector features. [SQLite FTS5 documentation](https://www.sqlite.org/fts5.html)
- Hybrid uses reciprocal rank fusion. Graph mode adds a weighted graph route with two hops, at most 12 incident edges per visited vertex, and at most 16 vertices in the next frontier. Each route emits up to 24 candidates. The trace stores raw route scores, fused selected scores, and graph edge paths.
- The answerer recognizes deployment, dependency, earlier incident, mitigation, and deployment-to-dependency-to-earlier-incident questions. See the demo and benchmark for supported wording. It quotes matched lines and validates each citation against the exact selected passage and version. It checks scoped relation values to avoid presenting one side of a known disagreement when the other side is outside the retrieved context.
- The context estimate is characters divided by four, rounded up per passage. Measurements include stage timings, route candidates, context estimate, and external cost. There is no provider token count. Reranking is deferred.

## Failure and threat model

| Scenario | MVP behavior |
| --- | --- |
| Cross-workspace request | The bearer identity selects a physically separate workspace database. Workspace or resource mismatches return 404. Query traces and feedback additionally require the query’s original actor. |
| Malicious instructions in sources | Text is indexed as data. The answerer has no model instruction channel, tools, or shell. A malicious authorized upload can still assert false operational facts that are quoted with provenance. |
| Crash after job claim | An expired lease permits reclamation. A stale attempt cannot commit after another worker takes the lease. |
| Unexpected indexing failure | Text, vector and graph writes share one transaction. Transient failures expose a `partial` status during backoff, with up to three attempts. Permanent failures are visible and can be requeued by an administrator. |
| Concurrent changes and deletion | A query and its stored result share a transaction. Deletion cascades through artifacts, versions, jobs, passages, embeddings, and relations. Queries whose candidates included the deleted document and their feedback are deleted as well. This is logical deletion from the live store. SQLite files, logs, backups, and exported reports have separate retention and sanitization concerns. |
| Slow or large input | Multipart and JSON bodies need bounded Content-Length. Text processing, graph traversal, result controls, and workspace capacities are bounded. A workspace supports 200 logical sources, 400 versions, and 4,000 passages. The service targets local use. Public deployments would need request-rate, wall-clock, proxy, and retention controls. |
| Unavailable worker | API readiness checks the datastore and schema. A stopped worker leaves jobs queued or awaiting lease recovery. Observe job state and worker logs for processing readiness. |

## Implemented deployment and deliberate deferrals

FastAPI and Pydantic provide the HTTP contract, SQLite provides migrations, indexing and job durability, Uvicorn runs the API, and pypdf extracts PDF text. The two-process local topology keeps all index writes atomic and lowers setup cost. SQLite serializes writers, and the dense scan and graph adjacency build are intentionally bounded by local workspace sizes.

The original brief recommended PostgreSQL/pgvector, SQLAlchemy/Alembic, Neo4j, and a Redis-backed task queue. TraceGraph uses SQLite for storage. The optional semantic mode computes embeddings locally and combines them with keyword search. The optional answer endpoint asks Groq to select source lines and returns verified excerpts. Learned reranking, broad extraction, coreference and OCR remain outside the implementation. [Model setup and data flow](model-answers.md)

## Project layout

| Path | Responsibility |
| --- | --- |
| [`app/web/`](../app/web/) | Browser UI, stylesheet, brand mark, and local font. |
| [`app/api.py`](../app/api.py), [`app/auth.py`](../app/auth.py) | HTTP endpoints, request validation, and workspace authentication. |
| [`app/ingest.py`](../app/ingest.py), [`app/text.py`](../app/text.py), [`app/pdf_parser.py`](../app/pdf_parser.py) | Queue processing, document parsing, passage splitting, vectors, and graph extraction. |
| [`app/query.py`](../app/query.py) | Version selection, retrieval, evidence search, and cited answers. |
| [`app/store.py`](../app/store.py), [`app/migrations/`](../app/migrations/), [`app/recovery.py`](../app/recovery.py) | SQLite schema, transactions, and backup and restore. |
| [`app/evaluation.py`](../app/evaluation.py), [`data/`](../data/) | Benchmark execution, synthetic documents, and evaluation cases. |
| [`tests/`](../tests/), [`scripts/verify_release.py`](../scripts/verify_release.py) | Automated tests and the Docker release check. |

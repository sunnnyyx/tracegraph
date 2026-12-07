# TraceGraph

[![TraceGraph checks](https://github.com/sunnnyyx/tracegraph/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sunnnyyx/tracegraph/actions/workflows/ci.yml)

TraceGraph is a versioned evidence retrieval tool for incident response. When an incident timeline is corrected after the fact, analysts can search the evidence effective at an earlier date and cite the exact version they found.

[Live app](https://tracegraph-production-07ed68d4.up.railway.app) · [Local setup](docs/getting-started.md) · [API](docs/api.md) · [Evaluation](docs/evaluation.md) · [Release checks](.github/workflows/ci.yml)

## Use the live workspace

1. Open the [live app](https://tracegraph-production-07ed68d4.up.railway.app) and select **Sign up** to create a private workspace, or **Log in** to return. Existing workspace members can use **Use a workspace token**. Upload Markdown, plain text, or a text-based PDF up to 2 MiB and wait for **Indexed**.
2. Choose **Semantic + keyword** and select **Search** to find passages by meaning and exact terms. TraceGraph runs the Potion Base 2M embedder on the application host and combines its ranking with SQLite full-text search. The service and effective-date filters apply to both rankings.
3. Choose **Ask Groq** in a workspace with Groq enabled. TraceGraph sends the question and up to six matching passages to Groq, validates the selected line ranges, and displays verbatim excerpts with citations. **Open citation** shows the source, effective version, and exact lines. TraceGraph abstains when the model returns no valid selection. [Model setup and data flow](docs/model-answers.md)

## Ask Groq and verify a citation

The screenshots show the live Groq result for the fictional **Reconciliation** guide in a sample-only view of the TraceGraph UI. For “When does ledger reconciliation restart?”, Ask Groq returns the exact sentence from line 3 of the cited version.

| Answer from cited passages | Source citation |
| --- | --- |
| [![TraceGraph showing a Groq answer from line 3 of the sample Reconciliation guide](docs/screenshots/ask-groq.jpg)](docs/screenshots/ask-groq.jpg) | [![TraceGraph citation viewer showing the exact sample passage and source version](docs/screenshots/answer-citation.jpg)](docs/screenshots/answer-citation.jpg) |

## Search and citation viewer

| Search results | Citation viewer |
| --- | --- |
| [![TraceGraph search results for the fictional payments incident](docs/screenshots/search.jpg)](docs/screenshots/search.jpg) | [![TraceGraph citation viewer showing the version date and exact source lines](docs/screenshots/citation.jpg)](docs/screenshots/citation.jpg) |

## What it does

- **Search evidence by effective date.** Store immutable revisions, retain the ingestion timestamp, and replay a snapshot of the sources effective at the time you choose.
- **Inspect a citation.** Open the source passage, its line range or PDF page, and the document version. Compare revised runbooks and incident timelines without mixing their text.
- **Find passages by meaning.** Optional local Potion embeddings combine with keyword ranks to retrieve existing documents without reindexing. Docker includes the model.
- **Ask a question and verify the answer.** With Groq enabled, TraceGraph returns exact lines from selected passages and links each excerpt to its source and version. [Model setup and data flow](docs/model-answers.md)
- **Trace incident relationships.** Compare keyword search, deterministic feature vectors, rank fusion, and a two-hop graph over recognized incident relations. The structured answerer verifies citations, surfaces conflicts, and abstains when evidence is missing.
- **Recover from a backup.** The indexing job queue, uploads, and indexes persist in SQLite. The local release check recreates containers and restores a snapshot into another volume before testing ingestion again.

## Quickstart

With Python 3.11+ and `make`, run from this directory.

```sh
make demo
```

The command installs the pinned runtime dependencies into `.venv`, starts the API and worker on loopback, and opens a temporary workspace seeded with fictional documents. Use the bearer token printed in the terminal to connect, then search for `payments-inc101` and open a citation. Press Ctrl+C to stop both processes. If the runtime dependencies are already installed, run `python -m app quickstart` directly.

For persistent storage or Docker Compose, use the [local setup guide](docs/getting-started.md).

## Evaluation

The first table is a **synthetic, grammar-aligned integration benchmark** with 48 questions and only eight multi-hop cases. Its high graph result measures in-grammar behavior. The 95% Wilson intervals show how uncertain an eight-case result is.

<!-- benchmark:start -->
| Mode | Recall@5 | MRR | Multi-hop complete (95% CI) | Abstention accuracy | Conflicts found | Citation precision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyword | 91.25% | 0.975 | 1/8 (2%–47%) | 41/48 | 8/8 | 100.0% |
| Vector | 92.50% | 0.912 | 2/8 (7%–59%) | 42/48 | 8/8 | 100.0% |
| Hybrid | 92.50% | 0.950 | 2/8 (7%–59%) | 42/48 | 8/8 | 100.0% |
| Graph | 100.00% | 1.000 | 8/8 (68%–100%) | 48/48 | 8/8 | 100.0% |
<!-- benchmark:end -->

On a separate authored holdout of 16 paraphrased and public-postmortem questions with seven distractor passages, graph-assisted search tied hybrid at **96.88% Recall@5 and 0.846 MRR**. A local pretrained MiniLM comparison reached **100% Recall@5 and 0.958 MRR**. Keyword search also reached **100% Recall@5**, with **0.828 MRR**. The holdout is small and the public reports are represented by attributed paraphrases. [Evaluation method and per-case results](docs/evaluation.md)

At the **4,000-passage cap**, local API-service hybrid search measured **115.0 ms p50 and 118.7 ms p95** over 48 searches. Upload and synchronous ingestion of a 100-passage file measured **7.5 ms p50 and 10.4 ms p95** over 24 insertions from 3,900 to 4,000 passages. These in-process benchmarks exclude HTTP and queue wait. [Capacity report](docs/capacity-report.json)

## Architecture

```mermaid
flowchart LR
    UI["Browser or API client"] --> API["FastAPI"]
    API -->|Original file and job| DB[("SQLite per workspace")]
    DB --> Worker["Indexing worker"]
    Worker -->|Passages and indexes| DB
    API --> Search["Version selection and retrieval"]
    DB --> Search
    Search --> Evidence["Passages or validated answers"]
    Evidence --> API
```

SQLite keeps the API, worker, and backup procedure portable on one host. This avoids the operational cost of a separate queue and pgvector service for a capped corpus. Reciprocal rank fusion combines unlike scoring systems without calibrating them against each other. Deterministic feature vectors keep the core benchmark reproducible. The MiniLM comparison runs in the evaluation harness. [Architecture and tradeoffs](docs/design.md)

## Known limitations

- Graph extraction and the built-in structured answerer use explicit patterns. The optional Groq answerer selects verbatim lines. Subjective questions and questions that need unsupported inferences can return no answer.
- Historical reads use effective time. Ingestion time is recorded for auditing. The API has no second system-time cutoff to reconstruct what the system knew before a backfill.
- PDFs need extractable text. The deployment is single-host and current results are measured against small benchmarks and a synthetic capacity test.
- Railway Free can sleep when idle and pause the service when its usage allowance runs out. [Railway deployment](docs/railway-deploy.md)

## Development and operations

The local test suite covers version selection, access, limits, concurrent writes, recovery, and citations. GitHub Actions is configured for Linux x86-64 on Python 3.12 and 3.13. Tagged runs also replay the benchmark, exercise Docker recovery, and scan the image.

- [Contributing and checks](docs/contributing.md)
- [Configuration and limits](docs/configuration.md)
- [Production deployment for real documents](docs/production-deploy.md)
- [Railway deployment](docs/railway-deploy.md)
- [Threat model and public-demo setup](docs/security.md)
- [Backup, restore, and scheduled snapshots](docs/recovery.md)
- [Release roadmap](docs/production-roadmap.md)

Project code is under the [MIT License](LICENSE). The bundled Inter font retains its [SIL Open Font License](app/web/assets/fonts/OFL.txt).

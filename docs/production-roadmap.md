# TraceGraph production milestones

TraceGraph currently runs as a Python API and worker. An operator can upload their own runbooks and reports, index document versions, and retrieve exact evidence. Structured incident answers use typed lines and supported question patterns. The same-origin investigation interface supports uploads, indexing status, version history, free-text search, and citation inspection. The repository contains no hosted model adapter, public release, or production operational history.

## 1. Make the backend reproducible

- Configure the API and worker through the environment template and validate settings with `python -m app config-check`.
- Generate administrator credentials for a named workspace. Give analysts separate bearer tokens for read and investigation access.
- Use the existing migrations, pinned dependencies, and container configuration. Run the test suite before changing retrieval or storage.

## 2. Validate the investigation workflow on independent documents

- Exercise upload, ingestion, and `POST /api/v1/search` with ordinary documents outside the synthetic benchmark. Search returns passages, versions, and exact line ranges for unrestricted question wording. Automated tests cover free-text search, as-of selection, and workspace isolation.
- Add a reviewed evaluation set from public or user-approved documents. Measure recall and citation correctness on that set.
- If general answer synthesis is in scope, choose a local or hosted model explicitly. Preserve version-scoped retrieval, enforce the context limit, and validate citations. Specify document handling and model cost before using a hosted service.
- Review the local upload, search, and citation workflow in the browser. Answer feedback remains available through the API.

## 3. Prepare the release

- Add continuous integration for tests, benchmark regression, and container builds.
- Run the [local release check](recovery.md) for migrations, container recreation, persistence, backup and restore, and a new upload after recovery.
- Document account provisioning and token rotation. Validate authorization and request limits at the deployed boundary.
- Start with one Linux host and a persistent local volume if the deployment needs a single instance. The API and worker share the SQLite store. A multi-host architecture requires a shared database and queue decision.

## 4. Deploy and verify

- Select the host and spending limit, then set production secrets and HTTPS. Keep document uploads private.
- Run a live smoke check through upload, indexing, search, citation inspection, and restart recovery.
- Publish a project README with architecture, an evaluation method, and the verified URL. Describe the implementation and measured results in the résumé after the release passes those checks.

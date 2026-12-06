# API reference

Open [Swagger UI](http://127.0.0.1:8000/docs) and use **Authorize** with your bearer token. The schema is available as [OpenAPI JSON](http://127.0.0.1:8000/openapi.json). The endpoints below use the `/api/v1` prefix.

| Method and path | Purpose |
| --- | --- |
| `GET /me` | Identify the authenticated user, role, and workspace. |
| `GET /health/live`, `GET /health/ready` | Check the API process and workspace database readiness. |
| `POST /workspaces/{workspace_id}/documents`, `GET /workspaces/{workspace_id}/documents` | Upload a document as an admin or list the workspace inventory. |
| `GET /documents/{document_id}/versions`, `DELETE /documents/{document_id}` | List source revisions or remove a source and its derived data as an admin. |
| `GET /jobs/{job_id}`, `POST /jobs/{job_id}/retry` | Check indexing status and errors or retry a failed job as an admin. |
| `POST /search` | Retrieve passages and a trace for a free-text question. |
| `GET /chunks/{chunk_id}` | Inspect a source passage, provenance, and neighboring passage IDs. |
| `POST /queries`, `GET /queries/{query_id}` | Submit a structured investigation or read a saved result and trace. |
| `POST /queries/{query_id}/feedback` | Record helpful, incomplete, or unsupported feedback. |
| `POST /admin/evaluations`, `GET /admin/evaluations/{run_id}` | Run the synthetic benchmark or inspect a completed evaluation as an admin. |

Search and investigation requests accept `workspace`, `question`, `mode`, and optional `service`, `as_of`, `start`, and `end` filters. Use timezone-aware ISO 8601 timestamps in API requests. `k` limits selected passages to 1–10, and `budget` limits estimated context to 100–2,000 tokens. Errors include `error.code`, `error.message`, and `request_id`. Responses also carry `X-Request-ID`.

With the default demo registry loaded and the example documents indexed, try a search and a structured investigation.

```sh
TRACEGRAPH_TOKEN="$(python -c 'import json, os; print(json.loads(os.environ["TRACEGRAPH_USERS"])[0]["token"])')"
TRACEGRAPH_URL=http://127.0.0.1:8000

curl -fsS "$TRACEGRAPH_URL/api/v1/search" \
  -H "Authorization: Bearer $TRACEGRAPH_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"workspace":"demo","question":"payments-inc101 deployment","mode":"hybrid"}'

curl -fsS "$TRACEGRAPH_URL/api/v1/queries" \
  -H "Authorization: Bearer $TRACEGRAPH_TOKEN" \
  -H 'Content-Type: application/json' \
  --data '{"workspace":"demo","question":"Which deployment preceded errors in payments-inc101, and which earlier incident involved its dependency?","mode":"graph"}'
```

The second request identifies deployment `rel-411`, dependency `orion-pool`, and earlier incident `river-delta`, with cited source lines. For programmatic uploads, Swagger exposes the multipart fields. The returned `job_id` can be polled at `GET /jobs/{job_id}`.

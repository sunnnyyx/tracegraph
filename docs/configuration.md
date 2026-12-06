## Configuration and limits

| Variable | Purpose |
| --- | --- |
| `TRACEGRAPH_USERS` | Required JSON registry of `name`, `workspace`, `role`, and `token`. Roles are `admin` and `analyst`. Each identity belongs to one workspace. |
| `TRACEGRAPH_DATA` | Native SQLite directory, default `.state`. The API and worker must use the same directory. Compose uses `/data`. |
| `TRACEGRAPH_CHUNK_CHARS` | Target passage length in characters. Defaults to 720 and accepts 320–1200. |
| `TRACEGRAPH_PORT` | Compose loopback port, default 8000. Use the `--port` flag for a native API. |
| `TRACEGRAPH_IMAGE` | Compose image tag, default `tracegraph-local:dev`. |

Use [.env.example](../.env.example) as a reference. Keep populated credentials and database backups private. Each workspace has a separate database, and saved investigations are scoped to the actor who created them. The UI keeps its bearer token in memory for the open tab.

The upload limit is 2 MiB, with up to 40 pages for text-based PDFs. Scanned PDFs need text extraction before upload. The storage caps are 200 logical sources, 400 versions, and 4,000 passages per workspace. Both the SQLite deployment and the deterministic ranking are designed for a single-host, bounded corpus.

| Deployment variable | Default and purpose |
| --- | --- |
| `TRACEGRAPH_READ_ONLY` | `0`. Set to `1` to block mutations and skip saving generated investigations. |
| `TRACEGRAPH_SEARCH_PER_MINUTE` | `60` per actor and workspace. |
| `TRACEGRAPH_QUERY_PER_MINUTE` | `30` per actor and workspace. |
| `TRACEGRAPH_AUTH_FAILURES_PER_MINUTE` | `15` per client address. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` by default. Trust only the reverse proxy addresses you control. |

The [production Compose file](../deploy/production.compose.yaml) adds restart policies and uses external volumes. Its optional volume names are `TRACEGRAPH_STATE_VOLUME` and `TRACEGRAPH_BACKUP_VOLUME`, which default to `tracegraph-production-data` and `tracegraph-production-backups`. Choose distinct volumes for separate instances.

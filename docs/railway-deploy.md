# Deploy TraceGraph on Railway

Use one Docker service to run the API and ingestion worker together, with SQLite on a Railway volume. A scheduled GitHub Actions request triggers TraceGraph to write and verify SQLite snapshots in a separate private Railway bucket. This profile starts with an empty workspace.

1. Create a service from the private TraceGraph repository using the root Dockerfile. Attach the persistent volume at `/data`.
2. Set the start command to `sh /app/railway-start.sh` and the health-check path to `/api/v1/health/ready`. Set `RAILWAY_RUN_UID=0` so the startup wrapper can prepare the volume directory and switch to the unprivileged TraceGraph user before running the app.
3. Set `TRACEGRAPH_USERS` with the production workspace identities and hashed bearer tokens. See the [security guide](security.md). Leave serverless sleep enabled and use a single replica.
4. Generate a Railway HTTPS domain after the deployment passes its health check. Confirm anonymous upload returns 401, analyst upload returns 403, and an authenticated admin can upload and retrieve a citation after a service restart.
5. Create a private Railway bucket. In the TraceGraph service variables, use bucket variable references to map `ENDPOINT`, `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY` and `BUCKET` to `TRACEGRAPH_BUCKET_ENDPOINT`, `TRACEGRAPH_BUCKET_REGION`, `TRACEGRAPH_BUCKET_ACCESS_KEY`, `TRACEGRAPH_BUCKET_SECRET_KEY` and `TRACEGRAPH_BUCKET_NAME`.
6. Generate a dedicated backup bearer token. Set its SHA-256 digest as `TRACEGRAPH_BACKUP_TOKEN_SHA256` in the TraceGraph service and the raw value as the GitHub Actions secret `TRACEGRAPH_BACKUP_TOKEN`. Set the repository Actions variable `TRACEGRAPH_RAILWAY_URL` to the HTTPS origin. The scheduler gets no bucket credentials or document data.
7. Trigger **Railway daily backup** once while the workspace contains only a test document. Confirm the bucket contains the snapshot and the workflow reports a verified restore. TraceGraph downloads each uploaded snapshot and restores it into temporary isolated storage. The workflow runs daily at 02:37 UTC and keeps the most recent seven snapshot dates per workspace. For a manual recovery, download the snapshot privately from the bucket and follow the [recovery guide](recovery.md).

Railway Free meters CPU, memory and storage. The dashboard requires Pro for native volume backup creation and schedules. Confirm the plan and monitor usage before storing real documents. The API starts again on an incoming request after sleep. Pending ingestion stays on the volume and can resume when the process comes back up. [Railway Free](https://docs.railway.com/pricing/free-plan) · [Railway buckets](https://docs.railway.com/storage-buckets)

## Personal accounts

The Railway startup wrapper enables accounts for the HTTPS origin from `RAILWAY_PUBLIC_DOMAIN` and starts the API and worker together. Set `TRACEGRAPH_ACCOUNT_ORIGIN` to the exact HTTPS origin without a trailing slash to override it, or set it to an empty value to disable password accounts. For a loopback test, use the matching HTTP origin and start the API with `--with-worker`.

Signup creates a username, password, and randomly identified personal workspace. Existing bearer-token workspaces remain private. Sessions use HTTP-only cookies and require the configured origin for browser writes. The default limit is eight personal accounts, configurable with `TRACEGRAPH_ACCOUNT_CAPACITY`. Each personal workspace can hold ten document versions up to 5 MiB total and 800 indexed passages. Free accounts use local search and citations. The workspace allowlist controls Groq.

The private backup bucket includes the account registry under `tracegraph/_accounts/` and the personal workspace files under their respective workspace prefixes. To recover, use an isolated data directory. Run `python -m app restore-accounts SNAPSHOT.backup` for the account database and `python -m app restore WORKSPACE SNAPSHOT.backup` for each matching workspace using snapshots from the same UTC date. Restored users sign in again. Password accounts currently have no automated password reset.

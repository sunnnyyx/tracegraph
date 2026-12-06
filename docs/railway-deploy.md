# Deploy TraceGraph on Railway

Use one Docker service to run the API and ingestion worker together. Railway attaches the SQLite volume to that service and schedules backups independently of the worker. This profile starts with an empty workspace.

1. Create a service from the private TraceGraph repository using the root Dockerfile. Attach the persistent volume at `/data`.
2. Set the start command to `sh /app/railway-start.sh` and the health-check path to `/api/v1/health/live`. Set `RAILWAY_RUN_UID=0` so the startup wrapper can prepare the volume directory and switch to the unprivileged TraceGraph user before running the app.
3. Set `TRACEGRAPH_USERS` with the production workspace identities and hashed bearer tokens. See the [security guide](security.md). Leave serverless sleep enabled and use a single replica.
4. Generate a Railway HTTPS domain after the deployment passes its health check. Confirm anonymous upload returns 401, analyst upload returns 403, and an authenticated admin can upload and retrieve a citation after a service restart.
5. Enable daily volume backups on the service's Backups tab. Create and restore a manual backup while the workspace contains only a test document, then verify the same citation. Keep a separate copy of important data and use the [recovery guide](recovery.md) for portable SQLite snapshots.

Railway Free meters CPU, memory, storage, and backups against its included usage credit. Confirm the workspace is on the Free plan before storing real documents. Monitor the usage and the volume size so the service can stay within the free limits. The API starts again on an incoming request after sleep. Pending ingestion stays on the volume and can resume when the process comes back up. [Railway Free](https://docs.railway.com/pricing/free-plan) · [Volume backups](https://docs.railway.com/volumes/backups)

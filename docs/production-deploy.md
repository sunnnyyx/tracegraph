# Deploy TraceGraph for real documents

This deployment starts with an empty workspace. Both services restart automatically and share a persistent data volume. A nightly job writes SQLite snapshots to a separate volume. Uploads require an administrator bearer token.

## 1. Prepare the host

Use a Linux server with Docker Engine, Docker Compose, systemd, and Caddy. Put the application checkout at `/srv/tracegraph`. When cloning the private repository directly on the host, use a read-only deploy key or another narrowly scoped credential.

Create a private `.env` in the project directory. Set `TRACEGRAPH_USERS` to a JSON registry with the workspace, an administrator, and any analysts. Use `token_sha256` entries for production as described in the [security guide](security.md). Keep the raw bearer tokens out of the repository and share each one only with its assigned user. A separate analyst token permits search and reading citations without upload permission.

## 2. Start the writable stack

Create the two external volumes once and start the services.

```sh
docker volume create tracegraph-production-data
docker volume create tracegraph-production-backups
docker compose -f compose.yaml -f deploy/production.compose.yaml up -d --build --wait
```

The database volume remains attached to the API and worker across container recreation. The backup volume is mounted at `/backups` in the API container. Protect both volumes as private document storage. Compose does not manage the lifecycle of these external volumes. [Docker Compose external volumes](https://docs.docker.com/reference/compose-file/volumes/#external)

## 3. Enable HTTPS

Keep the Compose port bound to loopback. Point the production hostname at the server, configure the server firewall and Caddy, and use the [Caddy template](../deploy/Caddyfile) with `TRACEGRAPH_DOMAIN` set in the Caddy service environment. Validate the resulting HTTPS endpoint before putting real documents on it.

Set `FORWARDED_ALLOW_IPS` to the actual reverse-proxy peer as seen by the API. With a host proxy and Docker port publishing, check the bridge address used on the server. Trust only the proxy peer. Confirm that a request through HTTPS has HSTS and that `/metrics` is unavailable through the public proxy.

## 4. Schedule and test backups

Install the units on the systemd host and replace `operations` with the registry workspace name. Enable one timer per workspace. The service assumes the checkout is at `/srv/tracegraph`.

```sh
sudo install -m 0644 deploy/tracegraph-backup@.service /etc/systemd/system/
sudo install -m 0644 deploy/tracegraph-backup@.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tracegraph-backup@operations.timer
sudo systemctl start tracegraph-backup@operations.service
sudo systemctl list-timers tracegraph-backup@operations.timer
```

The timer runs near 02:30 UTC each day and retains the latest seven successful snapshots for that workspace. Check the service journal and run a restore into a separate volume. These volumes share the same physical host. For recovery from host loss, keep a separate protected copy of the snapshots. See the [recovery guide](recovery.md).

## 5. Verify the live workspace

Before uploading sensitive documents, confirm the following on the live URL.

- An anonymous upload returns HTTP 401 and does not create a job.
- An analyst can search and open a citation. An analyst upload returns HTTP 403.
- An administrator can upload a test document that reaches Indexed.
- A query returns the exact test passage with its source and version after the containers restart.
- The scheduled backup job succeeded and its most recent snapshot restores into an isolated volume.

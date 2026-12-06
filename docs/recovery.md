# Local release verification and recovery

Run the release check from the project directory with Docker Desktop or Docker Engine running. It builds the image, uses two disposable Compose projects and volumes, and binds a temporary loopback port. It uploads a source with two versions, removes and recreates the containers, then restores an online backup into a fresh volume. The script checks historical and current citations, verifies that a later upload is absent from the snapshot, and confirms that the recovered worker can index a new upload.

```sh
python -m pip install -r requirements.txt -r requirements-test.txt
python -m unittest discover -s tests -v
python scripts/verify_release.py
```

## Make a backup

Use the workspace name from `TRACEGRAPH_USERS`. The backup contains the SQLite data for one workspace, including original uploaded files, versions, indexes, jobs, query traces, and feedback. Keep it private and store a copy outside the Docker volume. Workspace identities and bearer tokens come from runtime configuration and need separate secure provisioning.

For a native run, set `TRACEGRAPH_DATA` to the API's data directory before running:

```sh
mkdir -p backups
chmod 700 backups
python -m app backup incident-team backups/incident-team.backup
```

For an existing Docker deployment, run from the same Compose project and replace `incident-team` with your workspace:

```sh
mkdir -p backups
chmod 700 backups
docker compose exec -T api python -m app backup incident-team /data/incident-team.backup
docker compose cp api:/data/incident-team.backup backups/incident-team.backup
chmod 600 backups/incident-team.backup
```

Choose a new filename for each snapshot. The CLI uses SQLite’s online backup operation and checks database integrity before publishing the file. [Python SQLite backup documentation](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)

## Restore into an empty destination

Restore to the same workspace name in a fresh data directory or separate Compose project. Keep the destination API and worker stopped until the restore finishes. The restore checks backup format, workspace identity, database integrity, foreign keys, and the FTS index. It refuses to replace an existing database or its sidecar files.

For native recovery:

```sh
export TRACEGRAPH_DATA="$(mktemp -d)"
python -m app restore incident-team backups/incident-team.backup
```

Start the API and worker with that same directory and a registry that includes `incident-team`. Stop or move the original process before reusing its HTTP port.

For Docker recovery, use a **new** Compose project and an unused loopback port:

```sh
export TRACEGRAPH_PORT=8002
docker compose -p tracegraph-recovery run --rm --no-deps -T api sh -eu -c \
  'umask 077; cat > /tmp/tracegraph.backup; python -m app restore "$1" /tmp/tracegraph.backup' \
  tracegraph incident-team < backups/incident-team.backup
docker compose -p tracegraph-recovery up -d --wait
```

Sign in and verify the expected documents, versions, and citations against the backup date. Ordinary `docker compose down` keeps named volumes. Passing `--volumes` deletes the project's named volumes. [Docker Compose down documentation](https://docs.docker.com/reference/cli/docker/compose/down/)

## Scheduled snapshots

On a host with persistent private storage, schedule `python -m app backup-rotate WORKSPACE /path/to/private-backups --keep 7` once a day using the host scheduler. Set `TRACEGRAPH_DATA` to the live workspace directory and run the command as an operator with access to the database and backup path. The command completes a new snapshot before removing older copies from the same workspace’s scheduled sequence. It leaves manually named snapshots alone. Choose and verify a second storage location for backups that must survive host loss.

A native cron entry can look like this after adjusting the paths, workspace, and run time for your host.

```cron
17 2 * * * TRACEGRAPH_DATA=/srv/tracegraph/.state /srv/tracegraph/.venv/bin/python -m app backup-rotate incident-team /var/backups/tracegraph --keep 7
```

For Docker, run the same command inside the API container with a backup directory on a separate writable mount. Schedule it on the deployment host after choosing that mount. Run a restore drill before relying on the schedule.

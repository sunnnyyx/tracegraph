# Run TraceGraph locally

### Native Python

Use Python 3.11 or newer with SQLite FTS5. The project was verified with Python 3.12 on macOS and in a Linux ARM64 Docker container. Run these commands from the project directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

For a fresh setup, generate one registry and share it between the API and worker. This command creates a private `.env` file and refuses to overwrite an existing one.

```sh
(
  umask 077
  set -C
  printf "TRACEGRAPH_USERS='%s'\n" "$(python -m app credentials)" > .env
)
```

Start the API in one terminal.

```sh
. .venv/bin/activate
set -a
. ./.env
set +a
python -m app config-check
python -m app api
```

Run the same setup in a second terminal, with the worker as the final command.

```sh
. .venv/bin/activate
set -a
. ./.env
set +a
python -m app worker
```

Open the [TraceGraph UI](http://127.0.0.1:8000/) and choose **Connect workspace**. The generated administrator belongs to `demo`. In a terminal where the same `.env` is loaded, you can display the generated token for sign-in.

```sh
python -c 'import json, os; print(json.loads(os.environ["TRACEGRAPH_USERS"])[0]["token"])'
```

To use a different workspace on a fresh setup, generate its registry with `python -m app credentials --name operator --workspace incident-team`. To choose another native port, start the API with `python -m app api --port 8001`.

### Docker Compose

With Docker running and the same private `.env` file present, build and start the API and worker.

```sh
docker compose up --build -d --wait
```

The UI is at [localhost:8000](http://127.0.0.1:8000/) by default. Both containers use the same named volume mounted at `/data`. `docker compose down` stops the stack and retains the volume. The `--volumes` flag also deletes the volume and its data.

### Load the example documents

Use the native or Docker command that matches your setup. Native commands need the same environment as the running services.

```sh
python -m app seed demo
```

```sh
docker compose exec -T api python -m app seed demo
```

Wait for **Indexed** in the Documents tab, then search for `payments-inc101`. The CLI also has a standalone `python -m app demo` command that runs four investigations in a temporary workspace, covering a multi-hop answer, an older revision, conflicting runbook advice, and an abstention.

## Use the browser

1. **Upload.** Choose **Upload document** as an admin. Select a file and provide a title, a source key, a service, and an optional effective date.
2. **Wait for indexing.** The Documents tab shows when the worker has indexed the file. Open **View versions** to see the source’s history and upload a revision. A revision reuses the source key and needs a distinct effective time.
3. **Search.** Use the Investigate tab to submit a term or question. Hybrid is the default. You can choose another retrieval mode, limit the search to a service, or use **Version at a date** to inspect an earlier snapshot.
4. **Verify.** Choose **Open citation** on a result to see its numbered source lines. The viewer shows the effective timestamp and PDF page when available. **Copy citation** includes the stable version ID.

The interface uses a dark charcoal and orange palette, a TraceGraph node mark, and self-hosted Inter. The font license is bundled with the [UI assets](../app/web/assets/fonts/OFL.txt).

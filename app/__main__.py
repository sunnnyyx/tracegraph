"""Local demo, API, worker, and benchmark commands."""
import argparse
import json
import logging
import os
import time
from getpass import getpass
import secrets
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

from .accounts import Accounts, account_origin
from .auth import digest, identities
from .evaluation import evaluate, seed, seed_complete
from .ingest import worker
from .operations import configure_logging, read_only
from .quickstart import quickstart
from .query import Question, investigate
from .recovery import backup_workspace, copy_accounts, restore_workspace, rotate_backups
from .store import IDENTIFIER, Store, chunk_chars, data_dir


def display(result):
    print(f"\n{result['outcome'].upper()}  {result['answer']}")
    for claim in result["claims"]:
        for item in claim["citations"]:
            print(f"  {item['source']} · {item['effective_at']} · line {item['line']} · {item['quote']}")
    depths = [len(path) for path in result["trace"]["graph_paths"].values()]
    print(f"  Routes: {', '.join(result['trace']['routes'])} | graph path depth: {max(depths, default=0)}")


def demo():
    with TemporaryDirectory(prefix="tracegraph-demo-") as temp:
        store = Store(temp, "demo")
        store.migrate()
        seed_complete(store)
        for question in (
            Question("Which deployment preceded errors in payments-inc101, and which earlier incident involved its dependency?"),
            Question("Which deployment preceded errors in payments-inc101?", as_of="2025-01-20T00:00:00Z"),
            Question("What mitigation does runbook payments-recovery recommend?"),
            Question("Which deployment preceded errors in payments-inc901?"),
        ):
            print(f"\n{question.text}")
            if question.as_of:
                print(f"  As of {question.as_of}")
            display(investigate(store, "demo", question, persist=False))


def main():
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)
    credentials = commands.add_parser("credentials", help="generate an administrator identity registry")
    credentials.add_argument("--name", default="local-admin")
    credentials.add_argument("--workspace", default="demo")
    commands.add_parser("token-hash", help="read a bearer token privately and print its SHA-256 digest")
    commands.add_parser("worker-health", help="check the configured worker heartbeat")
    commands.add_parser("config-check", help="validate runtime settings without showing tokens")
    api = commands.add_parser("api", help="start the FastAPI process")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--with-worker", action="store_true", help="run the ingestion worker in the API process")
    commands.add_parser("worker", help="process queued jobs")
    seed_command = commands.add_parser("seed", help="enqueue synthetic documents in a configured workspace")
    seed_command.add_argument("workspace")
    backup = commands.add_parser("backup", help="snapshot a workspace database to a new file")
    backup.add_argument("workspace")
    backup.add_argument("file", type=Path)
    rotate = commands.add_parser("backup-rotate", help="snapshot a workspace and keep its most recent scheduled backups")
    rotate.add_argument("workspace")
    rotate.add_argument("directory", type=Path)
    rotate.add_argument("--keep", type=int, default=7)
    restore = commands.add_parser("restore", help="restore a backup into a new workspace database")
    restore.add_argument("workspace")
    restore.add_argument("file", type=Path)
    accounts_restore = commands.add_parser("restore-accounts", help="restore an account registry into fresh storage")
    accounts_restore.add_argument("file", type=Path)
    start = commands.add_parser("quickstart", help="start and open a disposable, seeded local workspace")
    start.add_argument("--port", type=int, default=0)
    start.add_argument("--no-browser", action="store_true")
    commands.add_parser("demo", help="run four offline investigations in a disposable workspace")
    evaluate_command = commands.add_parser("evaluate", help="run all four retrieval modes")
    evaluate_command.add_argument("--k", type=int, choices=(3, 5, 8), default=5)
    evaluate_command.add_argument("--output", type=Path)
    args = parser.parse_args()
    configure_logging(logging.INFO if args.command in {"api", "worker"} else logging.WARNING)
    if args.command == "credentials":
        if not IDENTIFIER.fullmatch(args.name) or not IDENTIFIER.fullmatch(args.workspace):
            parser.error("Use lowercase identifiers for the administrator name and workspace.")
        print(json.dumps([{"name": args.name, "workspace": args.workspace, "role": "admin", "token": secrets.token_urlsafe(32)}]))
    elif args.command == "token-hash":
        token = getpass("Bearer token: ")
        if not (24 <= len(token) <= 128 and token.isascii() and token.isprintable()
                and not any(char.isspace() for char in token)):
            parser.error("Provide a valid TraceGraph bearer token.")
        print(digest(token).hex())
    elif args.command == "worker-health":
        heartbeat = os.getenv("TRACEGRAPH_WORKER_HEARTBEAT")
        try:
            if heartbeat and time.time() - Path(heartbeat).stat().st_mtime <= 90:
                return
        except OSError:
            pass
        parser.error("Worker heartbeat is unavailable or stale.")
    elif args.command == "config-check":
        try:
            actors = identities()
            width = chunk_chars()
            readonly = read_only()
        except RuntimeError as error:
            parser.error(str(error))
        print(json.dumps({
            "data_directory": str(data_dir().resolve()),
            "workspace_count": len({actor.workspace for actor in actors}),
            "identity_count": len(actors),
            "chunk_chars": width,
            "read_only": readonly,
        }, indent=2))
    elif args.command == "api":
        import uvicorn
        if args.with_worker:
            from .api import app
            app.state.embedded_worker = True
            uvicorn.run(app, host=args.host, port=args.port, access_log=False, log_config=None, workers=1)
        else:
            uvicorn.run("app.api:app", host=args.host, port=args.port, access_log=False, log_config=None)
    elif args.command == "worker":
        width = chunk_chars()
        stores = [Store(data_dir(), workspace) for workspace in sorted({item.workspace for item in identities()})]
        for store in stores:
            store.migrate()
        if account_origin():
            parser.error("Start the API with --with-worker when password accounts are enabled.")
        worker(lambda: stores, chunk_chars=width)
    elif args.command == "seed":
        if args.workspace not in {item.workspace for item in identities() if item.role == "admin"}:
            parser.error("Supply an administrator's configured workspace.")
        store = Store(data_dir(), args.workspace)
        store.migrate()
        jobs = list(seed(store))
        print(json.dumps(jobs, indent=2))
    elif args.command in {"backup", "backup-rotate", "restore"}:
        if not IDENTIFIER.fullmatch(args.workspace):
            parser.error("Use a valid lowercase workspace identifier.")
        store = Store(data_dir(), args.workspace)
        try:
            if args.command == "backup":
                backup_workspace(store, args.file)
                print(f"Backed up {store.workspace} to {args.file}")
            elif args.command == "backup-rotate":
                print(f"Backed up {store.workspace} to {rotate_backups(store, args.directory, args.keep)}")
            else:
                restore_workspace(store, args.file)
                print(f"Restored {store.workspace} to {store.path}")
        except (OSError, ValueError) as error:
            parser.error(str(error))
        except sqlite3.Error as error:
            parser.error(f"SQLite {args.command} failed: {error}")
    elif args.command == "restore-accounts":
        try:
            copy_accounts(args.file, Accounts(data_dir()).path)
        except (OSError, ValueError, sqlite3.Error) as error:
            parser.error(str(error))
    elif args.command == "quickstart":
        try:
            quickstart(port=args.port, open_browser=not args.no_browser)
        except (OSError, RuntimeError, ValueError) as error:
            parser.error(str(error))
    elif args.command == "demo":
        demo()
    elif args.command == "evaluate":
        report = evaluate(args.k)
        if args.output:
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            print(f"Saved {report['case_count']} cases across {len(report['modes'])} modes to {args.output}")
        else:
            print(json.dumps(report, indent=2))
        if any(mode["aggregate"]["error_rate"] for mode in report["modes"].values()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()

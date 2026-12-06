"""Launch a disposable, pre-seeded workspace for local evaluation."""
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

from .auth import digest
from .evaluation import seed_complete
from .store import Store


def quickstart(*, port: int, open_browser: bool) -> None:
    if not 0 <= port <= 65535:
        raise ValueError("Port must be between 0 and 65535.")
    if port == 0:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
    token = secrets.token_urlsafe(32)
    registry = [{"name": "demo-admin", "workspace": "demo", "role": "admin", "token_sha256": digest(token).hex()}]
    with TemporaryDirectory(prefix="tracegraph-quickstart-") as folder:
        store = Store(Path(folder), "demo")
        store.migrate()
        seed_complete(store)
        env = {**os.environ, "TRACEGRAPH_USERS": json.dumps(registry), "TRACEGRAPH_DATA": folder,
               "TRACEGRAPH_READ_ONLY": "0",
               "TRACEGRAPH_WORKER_HEARTBEAT": str(Path(folder) / "worker.heartbeat")}
        processes: list[subprocess.Popen[bytes]] = []
        try:
            for command in (("api", "--port", str(port)), ("worker",)):
                processes.append(subprocess.Popen([sys.executable, "-m", "app", *command], env=env))
            base = f"http://127.0.0.1:{port}/"
            for _ in range(100):
                if any(process.poll() is not None for process in processes):
                    raise RuntimeError("A quickstart service exited during startup.")
                try:
                    with urlopen(base + "api/v1/health/ready", timeout=1):
                        break
                except URLError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("The quickstart API did not become ready.")
            print(f"\nTraceGraph is available at {base}\nBearer token: {token}\nPress Ctrl+C to stop.\n", flush=True)
            if open_browser:
                webbrowser.open(base)
            while all(process.poll() is None for process in processes):
                time.sleep(0.25)
            raise RuntimeError("A quickstart service exited unexpectedly.")
        except KeyboardInterrupt:
            pass
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

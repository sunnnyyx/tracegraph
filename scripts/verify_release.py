"""Exercise Docker build, volume persistence, and recovery with disposable data."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen

PROJECT = Path(__file__).resolve().parents[1]
WORKSPACE = "release-check"
SOURCE = "maintenance-notes"
OLD_TIME = "2025-06-01T08:00:00Z"
NEW_TIME = "2025-06-02T08:00:00Z"
OLD = "The Driftwood maintenance window begins at 18:00 UTC."
NEW = "The Driftwood maintenance window begins at 20:00 UTC."


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ReleaseCheck:
    def __init__(self, image):
        self.token = secrets.token_urlsafe(32)
        self.port = unused_port()
        self.name = "tracegraph-check-" + secrets.token_hex(5)
        self.env = {
            **os.environ,
            "TRACEGRAPH_IMAGE": image,
            "TRACEGRAPH_PORT": str(self.port),
            "TRACEGRAPH_USERS": json.dumps([{
                "name": "release-operator", "workspace": WORKSPACE, "role": "admin", "token": self.token,
            }]),
        }

    def compose(self, suffix, *args, **options):
        return subprocess.run(
            ["docker", "compose", "--project-name", f"{self.name}-{suffix}", *args],
            cwd=PROJECT, env=self.env, check=True, timeout=options.pop("timeout", 120), **options,
        )

    def request(self, path, body=None, content_type="application/json"):
        headers = {"Authorization": f"Bearer {self.token}"}
        if body is not None:
            headers["Content-Type"] = content_type
        with urlopen(Request(f"http://127.0.0.1:{self.port}{path}", body, headers), timeout=5) as response:
            raw = response.read()
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    def upload(self, passage, effective_at, source=SOURCE):
        boundary = "tracegraph-" + secrets.token_hex(12)
        parts: list[str] = []
        metadata = {"source": source, "title": "Driftwood maintenance notes",
                    "service": "driftwood", "effective_at": effective_at}
        for key, value in metadata.items():
            parts.extend((f"--{boundary}", f'Content-Disposition: form-data; name="{key}"', "", value))
        parts.extend((
            f"--{boundary}", 'Content-Disposition: form-data; name="file"; filename="maintenance.md"',
            "Content-Type: text/markdown", "", "# Maintenance\r\n\r\n" + passage, f"--{boundary}--", "",
        ))
        return self.request(
            f"/api/v1/workspaces/{WORKSPACE}/documents", "\r\n".join(parts).encode(),
            f"multipart/form-data; boundary={boundary}",
        )

    def wait_for_job(self, job_id):
        until = time.monotonic() + 35
        while time.monotonic() < until:
            job = self.request(f"/api/v1/jobs/{job_id}")
            if job["status"] == "complete":
                return
            if job["status"] == "failed":
                raise RuntimeError(f"Indexing failed: {job['error']}")
            time.sleep(0.2)
        raise TimeoutError("The worker did not finish ingestion.")

    def inspect_workspace(self, suffix, old, current):
        page = self.request("/")
        assert b"TraceGraph" in page and b"/assets/workspace.js" in page
        assert b"showCitation" in self.request("/assets/workspace.js")
        versions = self.request(f"/api/v1/documents/{current['document_id']}/versions")["versions"]
        assert [row["version_id"] for row in versions] == [current["version_id"], old["version_id"]]
        for version, quoted, cutoff in ((current, NEW, None), (old, OLD, OLD_TIME)):
            query = {"workspace": WORKSPACE, "question": "When does the Driftwood maintenance window begin?"}
            if cutoff:
                query["as_of"] = cutoff
            search = self.request("/api/v1/search", json.dumps(query).encode())
            passage = search["matches"][0]
            assert passage["version_id"] == version["version_id"] and passage["passage"] == quoted
            citation = self.request(f"/api/v1/chunks/{passage['chunk_id']}")
            assert citation["passage"] == quoted and citation["first_line"] == 3
        self.compose(suffix, "exec", "-T", "api", "python", "-c", """
import hashlib
import sys

from app.store import Store, data_dir

with Store(data_dir(), sys.argv[1]).connection() as db:
    artifacts = db.execute(
        "SELECT artifact, digest FROM versions WHERE id IN (?, ?)", sys.argv[2:]
    ).fetchall()
    assert len(artifacts) == 2
    for artifact, digest in artifacts:
        assert hashlib.sha256(artifact).hexdigest() == digest
""", WORKSPACE, old["version_id"], current["version_id"])

    def run(self, backup_file, build):
        if build:
            self.compose("live", "build", "api", timeout=600)
            print("PASS Docker image build", flush=True)
        self.compose("live", "up", "-d", "--wait", "--wait-timeout", "60", "--no-build")
        old = self.upload(OLD, OLD_TIME)
        current = self.upload(NEW, NEW_TIME)
        self.wait_for_job(old["job_id"])
        self.wait_for_job(current["job_id"])
        self.inspect_workspace("live", old, current)

        self.compose("live", "down")
        self.compose("live", "up", "-d", "--wait", "--wait-timeout", "60", "--no-build")
        self.inspect_workspace("live", old, current)
        print("PASS Volume persistence across container removal and recreation", flush=True)

        self.compose("live", "exec", "-T", "api", "python", "-m", "app", "backup",
                     WORKSPACE, "/data/release-check.backup")
        self.compose("live", "cp", "api:/data/release-check.backup", str(backup_file))
        backup_file.chmod(0o600)
        post_backup = self.upload("This source was added after the backup.", NEW_TIME, "post-backup")
        self.wait_for_job(post_backup["job_id"])
        self.compose("live", "down")

        with backup_file.open("rb") as snapshot:
            self.compose(
                "restored", "run", "--rm", "--no-deps", "-T", "api", "sh", "-eu", "-c",
                'umask 077; cat > /tmp/tracegraph.backup; python -m app restore "$1" /tmp/tracegraph.backup',
                "tracegraph", WORKSPACE, stdin=snapshot,
            )
        self.compose("restored", "up", "-d", "--wait", "--wait-timeout", "60", "--no-build")
        self.inspect_workspace("restored", old, current)
        docs = self.request(f"/api/v1/workspaces/{WORKSPACE}/documents")["documents"]
        assert [entry["source"] for entry in docs] == [SOURCE]
        new_upload = self.upload("The recovered worker indexed this document.", NEW_TIME, "recovered")
        self.wait_for_job(new_upload["job_id"])
        print("PASS Backup restored into a fresh volume with both versions and exact citations", flush=True)
        print("PASS Recovered worker accepted and indexed a new upload", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="tracegraph-local:release-check")
    parser.add_argument("--skip-build", action="store_true", help="use an already verified local image")
    options = parser.parse_args()
    verification = ReleaseCheck(options.image)
    try:
        with tempfile.TemporaryDirectory(prefix="tracegraph-release-") as directory:
            verification.run(Path(directory) / "release-check.backup", not options.skip_build)
    finally:
        for suffix in ("restored", "live"):
            try:
                verification.compose(suffix, "down", "--volumes")
            except (OSError, subprocess.SubprocessError) as error:
                print(f"Cleanup failed for {verification.name}-{suffix}: {error}", flush=True)


if __name__ == "__main__":
    main()

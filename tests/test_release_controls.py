"""Exercise public demo restrictions, operational controls, and SQLite concurrency."""
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app.api import app
from app.auth import digest
from app.ingest import perform_one, upload
from app.query import Question, search
from app.recovery import rotate_backups
from app.store import Store

TOKEN = "release-test-" + "x" * 32
REGISTRY = [{"name": "operator", "workspace": "test", "role": "admin", "token_sha256": digest(TOKEN).hex()}]
HEADERS = {"Authorization": "Bearer " + TOKEN}
PAYLOAD = {"workspace": "test", "question": "migration scheduler"}
FORM = {"source": "migration-guide", "title": "Migration", "service": "storage",
        "effective_at": "2025-01-01T00:00:00Z"}


def configure(folder, **values):
    return patch.dict(os.environ, {"TRACEGRAPH_USERS": json.dumps(REGISTRY), "TRACEGRAPH_DATA": folder,
                                  "TRACEGRAPH_READ_ONLY": "0", **values})


class OperationsTest(unittest.TestCase):
    def test_read_only_mode_and_headers(self):
        with TemporaryDirectory() as folder, configure(folder, TRACEGRAPH_READ_ONLY="1"):
            with TestClient(app, base_url="https://testserver") as client:
                self.assertTrue(client.get("/api/v1/me", headers=HEADERS).json()["read_only"])
                search_result = client.post("/api/v1/search", headers=HEADERS, json=PAYLOAD)
                self.assertEqual(search_result.status_code, 200)
                self.assertIn("max-age=", search_result.headers["strict-transport-security"])
                self.assertEqual(search_result.headers["x-content-type-options"], "nosniff")
                self.assertNotIn("access-control-allow-origin", search_result.headers)
                query = client.post("/api/v1/queries", headers=HEADERS, json=PAYLOAD)
                self.assertEqual(query.status_code, 201)
                self.assertEqual(client.get("/api/v1/queries/" + query.json()["id"], headers=HEADERS).status_code, 404)
                self.assertEqual(client.post("/api/v1/workspaces/test/documents", headers=HEADERS).status_code, 403)
                self.assertEqual(client.delete("/api/v1/documents/id", headers=HEADERS).status_code, 403)
                self.assertIn('route="/api/v1/search",status="200"', client.get("/metrics", headers=HEADERS).text)

    def test_rate_limits(self):
        with TemporaryDirectory() as folder, configure(folder, TRACEGRAPH_SEARCH_PER_MINUTE="1",
                                                         TRACEGRAPH_AUTH_FAILURES_PER_MINUTE="2"):
            with TestClient(app) as client:
                self.assertEqual(client.post("/api/v1/search", headers=HEADERS, json=PAYLOAD).status_code, 200)
                blocked = client.post("/api/v1/search", headers=HEADERS, json=PAYLOAD)
                self.assertEqual((blocked.status_code, blocked.headers["retry-after"]), (429, "60"))
                self.assertEqual(client.get("/api/v1/me").status_code, 401)
                self.assertEqual(client.get("/api/v1/me").status_code, 401)
                self.assertEqual(client.get("/api/v1/me").status_code, 429)

    def test_worker_and_api_concurrent_writes(self):
        with TemporaryDirectory() as folder, configure(folder):
            with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
                def enqueue(index):
                    return client.post("/api/v1/workspaces/test/documents", headers=HEADERS,
                                       data={**FORM, "source": f"migration-{index}"},
                                       files={"file": ("test.txt", f"Scheduler note {index}", "text/plain")})

                self.assertEqual(enqueue(0).status_code, 202)
                writer = pool.submit(lambda: [enqueue(index) for index in range(1, 8)])
                worker = pool.submit(lambda: [perform_one(app.state.stores["test"]) for _ in range(12)])
                self.assertTrue(all(result.status_code == 202 for result in writer.result()))
                worker.result()
                while perform_one(app.state.stores["test"]):
                    pass
                with app.state.stores["test"].connection() as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                    self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                    self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                    self.assertEqual(db.execute("SELECT count(*) FROM jobs WHERE status='complete'").fetchone()[0], 8)

    def test_rotation_removes_only_its_scheduled_backups(self):
        with TemporaryDirectory() as folder:
            store = Store(folder, "test")
            store.migrate()
            directory = store.path.parent / "backups"
            earlier = rotate_backups(store, directory, 1)
            manual = directory / "manual.backup"
            manual.write_text("manual copy")
            latest = rotate_backups(store, directory, 1)
            self.assertEqual(set(directory.iterdir()), {latest, manual})
            self.assertFalse(earlier.exists())


class VersionPropertyTest(unittest.TestCase):
    @settings(max_examples=12, deadline=None, database=None)
    @given(st.lists(st.integers(min_value=1, max_value=25), min_size=1, max_size=5, unique=True),
           st.integers(min_value=1, max_value=26))
    def test_snapshot_selects_latest_effective_revision(self, days, cutoff):
        with TemporaryDirectory() as folder:
            store = Store(folder, "test")
            store.migrate()
            for day in days:
                upload(store, **{**FORM, "effective_at": f"2025-01-{day:02}T00:00:00Z"},
                       filename="guide.txt", mime="text/plain", raw=f"Migration scheduler revision {day}".encode())
                self.assertTrue(perform_one(store))
            expected = max((day for day in days if day <= cutoff), default=None)
            evidence = search(store, Question("migration scheduler", mode="keyword",
                                              as_of=f"2025-01-{cutoff:02}T00:00:00Z"))["matches"]
            self.assertEqual([item["passage"] for item in evidence],
                             [f"Migration scheduler revision {expected}"] if expected else [])

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.accounts import COOKIE, Accounts
from app.api import app
from app.recovery import copy_accounts
from app.store import Problem

ORIGIN = "https://tracegraph.test"
PASSWORD = "test password with spaces"
OWNER_TOKEN = "test-configured-owner-bearer-value"


class AccountsTest(unittest.TestCase):
    def test_new_accounts_can_index_search_and_never_read_another_workspace(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "TRACEGRAPH_USERS": json.dumps([
                {"name": "owner", "role": "admin", "workspace": "operations", "token": OWNER_TOKEN}
            ]),
            "TRACEGRAPH_DATA": folder, "TRACEGRAPH_ACCOUNT_ORIGIN": ORIGIN, "TRACEGRAPH_ACCOUNT_CAPACITY": "2",
        }))
        self.enterContext(patch.object(app.state, "embedded_worker", True, create=True))
        client = self.enterContext(TestClient(app, base_url=ORIGIN))
        other = TestClient(app, base_url=ORIGIN)
        origin = {"Origin": ORIGIN}

        def credentials(username):
            return {"username": username, "password": PASSWORD}

        def signup_and_login(browser, username):
            self.assertEqual(browser.post("/api/v1/auth/signup", json=credentials(username), headers=origin).status_code, 201)
            response = browser.post("/api/v1/auth/login", json=credentials(username), headers=origin)
            self.assertEqual(response.status_code, 200)
            for attribute in ("HttpOnly", "Secure", "SameSite=strict"):
                self.assertIn(attribute, response.headers["Set-Cookie"])
            return browser.get("/api/v1/me").json()["workspace"]

        self.assertEqual(client.post("/api/v1/auth/signup", json=credentials("alice")).status_code, 403)
        first = signup_and_login(client, "alice")
        second = signup_and_login(other, "bobby")
        self.assertNotEqual(first, second)
        self.assertEqual(client.post("/api/v1/auth/signup", json=credentials("third"), headers=origin).status_code, 409)
        self.assertEqual(client.get("/api/v1/workspaces/operations/documents").status_code, 404)
        self.assertEqual(client.get("/metrics").status_code, 401)
        self.assertEqual(client.post("/api/v1/admin/evaluations", json={}, headers=origin).status_code, 403)
        self.assertEqual(client.get("/api/v1/me", headers={"Authorization": f"Bearer {OWNER_TOKEN}"}).json()["workspace"], "operations")

        upload = f"/api/v1/workspaces/{first}/documents"
        fields = {"source": "private-note", "title": "Note", "service": "support", "effective_at": "2025-01-01T00:00:00Z"}
        quote = "Only Alice can read this issue report."
        self.assertEqual(client.post(upload, data=fields, files={"file": ("note.txt", quote)}).status_code, 403)
        response = client.post(upload, headers=origin, data=fields, files={"file": ("note.txt", quote)})
        self.assertEqual(response.status_code, 202, response.text)
        job = "/api/v1/jobs/" + response.json()["job_id"]
        for _ in range(60):
            if client.get(job).json()["status"] == "complete":
                break
            time.sleep(.05)
        else:
            self.fail("The embedded worker did not discover the new account workspace.")
        self.assertEqual(other.get(job).status_code, 404)
        self.assertEqual(other.get(upload).status_code, 404)
        search = {"workspace": first, "question": "Alice issue report", "mode": "keyword"}
        results = client.post("/api/v1/search", json=search, headers=origin).json()["matches"]
        self.assertEqual(results[0]["passage"], quote)
        self.assertEqual(other.get("/api/v1/chunks/" + results[0]["chunk_id"]).status_code, 404)
        self.assertEqual(other.post("/api/v1/search", json=search, headers=origin).status_code, 404)
        self.assertEqual(other.post("/api/v1/search", json={**search, "workspace": second}, headers=origin).json()["matches"], [])

        old_session = client.cookies.get(COOKIE)
        assert old_session is not None
        self.assertEqual(client.post("/api/v1/auth/logout", json={}, headers=origin).status_code, 200)
        client.cookies.set(COOKIE, old_session)
        self.assertEqual(client.get("/api/v1/me").status_code, 401)
        client.cookies.clear()
        self.assertEqual(client.post("/api/v1/auth/login", json=credentials("alice"), headers=origin).status_code, 200)
        self.assertEqual(client.get("/api/v1/me").json()["workspace"], first)

        recovered = Accounts(Path(folder) / "restore")
        copy_accounts(app.state.accounts.path, recovered.path)
        self.assertEqual(set(recovered.stores()), {first, second})
        with self.assertRaises(Problem):
            recovered.authenticate(client.cookies.get(COOKIE))
        self.assertEqual(recovered.authenticate(recovered.login("alice", PASSWORD)).workspace, first)

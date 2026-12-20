"""HTTP server and session-isolation tests for Dungeon Master web demo."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from dungeon_master.server import create_server


class TestDemoServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.server = create_server(Path(self.tmp.name), host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def _req(
        self, path: str, body: dict | None = None, session_id: str | None = None
    ) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        headers = {}
        if session_id:
            headers["X-Session-Id"] = session_id
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_health_and_homepage(self) -> None:
        status, payload = self._req("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")

        with self.opener.open(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("The Guild Hall", html)
            self.assertIn("Agent 365", html)

        with self.opener.open(f"http://127.0.0.1:{self.port}/blog", timeout=5) as resp:
            blog = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("Microsoft", blog)
            self.assertIn("Agent 365", blog)

    def test_session_isolation_and_full_loop(self) -> None:
        s1 = "sess_alpha_12345"
        s2 = "sess_beta_67890"

        status, tok = self._req(
            "/api/issue",
            {"actor": "rogue-1", "paths": ["docs/a.md"], "tools": ["write_file"]},
            session_id=s1,
        )
        self.assertEqual(status, 200)

        # Session 2 should not see Session 1's token
        _, state2 = self._req("/api/state", session_id=s2)
        self.assertEqual(state2["state"]["tokens"], {})

        # Complete Propose -> Verify -> Check in Session 1
        status, prop = self._req(
            "/api/propose",
            {"token_id": tok["token_id"], "path": "docs/a.md", "tool": "write_file", "content": "hi"},
            session_id=s1,
        )
        self.assertEqual(status, 200)

        status, _ = self._req(
            "/api/verify",
            {"proposal_id": prop["proposal_id"], "verifier": "paladin-1", "next_actor": "rogue-2"},
            session_id=s1,
        )
        self.assertEqual(status, 200)

        status, gate = self._req("/api/check", {"path": "docs/a.md"}, session_id=s1)
        self.assertEqual(status, 200)
        self.assertTrue(gate["allowed"])

        # Reset Session 1
        status, reset = self._req("/api/reset", {}, session_id=s1)
        self.assertEqual(status, 200)
        self.assertTrue(reset["reset"])
        _, state1_after = self._req("/api/state", session_id=s1)
        self.assertEqual(state1_after["state"]["tokens"], {})


if __name__ == "__main__":
    unittest.main()

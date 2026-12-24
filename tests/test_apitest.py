"""API testing (blueprint 606) against a REAL local test server: GET with pretty JSON, an error status, a write that needs
approval, refused private-network hosts, and no cross-host redirects."""
import http.server
import json
import threading

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.dev import apitest as A
from pacman_ai.ext.registry import CallContext


class _H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj, extra=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"ok": True, "version": "1.2"})
        elif self.path == "/away":
            self._send(302, {}, {"Location": "https://example.com/elsewhere"})
        else:
            self._send(404, {"error": "no such route"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self._send(201, {"got": json.loads(self.rfile.read(n) or b"{}")})


class Api(PMCase):
    def setUp(self):
        super().setUp()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def test_get_error_post_and_refusals(self):
        out = A.call(self.base + "/health")
        self.assertIn("GET " + self.base + "/health -> 200 in", out)
        self.assertIn('"version": "1.2"', out)
        self.assertIn("-> 404", A.call(self.base + "/nope"))
        self.assertIn("-> 302", A.call(self.base + "/away"))                      # reported, not followed to another host
        self.assertIn('"got": {\n    "name": "x"', A.call(self.base + "/items", "POST", '{"name": "x"}'))
        for bad in ("http://192.168.1.10/api", "http://10.0.0.5:8080/"):
            with self.assertRaises(PermissionError):
                A.call(bad)
        with self.assertRaises(ValueError):
            A.call(self.base + "/items", "POST", "not json")

    def test_writes_ask_reads_dont(self):
        app = self.make_app()
        self.assertEqual(A.risk({"method": "GET"})[0], 1)
        self.assertGreaterEqual(A.risk({"method": "DELETE", "url": "x"})[0], 3)
        yes = AlwaysYes()
        r = app.registry.call("api.test", {"url": self.base + "/items", "method": "POST", "body": '{"a": 1}'}, CallContext(approver=yes))
        self.assertTrue(r.ok, r.output)
        self.assertTrue(yes.requests)                                                # it asked first

    def test_phrases(self):
        self.assertEqual(offline.intent("test my api at localhost:5000/health"), {"tool": "api.test", "args": {"url": "localhost:5000/health"}})
        self.assertEqual(offline.intent("get http://127.0.0.1:8000/users"), {"tool": "api.test", "args": {"url": "http://127.0.0.1:8000/users", "method": "GET"}})

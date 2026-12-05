import http.client
import json
import os
import stat
import unittest

from base import PMCase
from pacman_ai.interface.hud import HudServer


class Hud(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.cfg.set("hud.allow_actions", False)       # the Windows desktop app turns this on; the standalone HUD is read-only unless asked
        self.hud = HudServer(self.app, port=0)
        self.port = self.hud.start()
        self.addCleanup(self.hud.stop)

    def req(self, method, path, headers=None, body=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        return r.status, dict(r.getheaders()), data

    def auth(self):
        return {"Authorization": "Bearer " + self.hud.token}

    def post(self, path, obj, extra=None):
        h = {**self.auth(), "X-PacMan": "1", "Content-Type": "application/json", **(extra or {})}
        return self.req("POST", path, h, json.dumps(obj))

    @__import__("unittest").skipIf(__import__("os").name == "nt", "POSIX file permission bits do not exist on Windows")
    def test_token_file_private_and_stable(self):
        p = self.hud.token
        self.assertGreaterEqual(len(p), 32)
        from pacman_ai.interface import hud as H
        mode = stat.S_IMODE(os.stat(H.token_path()).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual(H.load_token(), p)

    def test_requires_token(self):
        self.assertEqual(self.req("GET", "/")[0], 401)
        self.assertEqual(self.req("GET", "/api/state")[0], 401)
        self.assertEqual(self.req("GET", "/api/state", {"Authorization": "Bearer nope"})[0], 401)
        self.assertEqual(self.req("GET", "/?token=wrong")[0], 401)
        self.assertEqual(self.req("POST", "/api/estop", {"X-PacMan": "1"}, "{}")[0], 401)

    def test_token_exchange_sets_strict_cookie(self):
        st, h, _ = self.req("GET", "/?token=" + self.hud.token)
        self.assertEqual(st, 303)
        cookie = h["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual(h["Location"], "/")
        st, _, body = self.req("GET", "/", {"Cookie": cookie.split(";")[0]})
        self.assertEqual(st, 200)
        self.assertIn(b"PAC", body)

    def test_host_header_checked_against_dns_rebinding(self):
        self.assertEqual(self.req("GET", "/api/state", self.auth(), host="evil.example.com")[0], 421)
        self.assertEqual(self.req("GET", "/api/state", self.auth(), host=f"evil.com:{self.port}")[0], 421)
        self.assertEqual(self.req("GET", "/api/state", self.auth(), host=f"localhost:{self.port}")[0], 200)

    def test_security_headers_and_no_inline_script(self):
        st, h, body = self.req("GET", "/", self.auth())
        csp = h["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(h["X-Frame-Options"], "DENY")
        self.assertNotIn(b"<script>", body)
        js = self.req("GET", "/hud.js", self.auth())[2]
        self.assertNotIn(b"innerHTML", js)                  # text from the web is only ever shown via textContent

    def test_state_snapshot_is_redacted(self):
        from pacman_ai.util import register_secret
        register_secret("SUPERSECRETVALUE123")
        self.app.board.create("please use SUPERSECRETVALUE123 now", "user")
        st, _, body = self.req("GET", "/api/state", self.auth())
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertNotIn("SUPERSECRETVALUE123", body.decode())
        for k in ("version", "tasks", "alerts", "approvals", "health", "missions", "estop", "actions"):
            self.assertIn(k, d)
        self.assertFalse(d["actions"])

    def test_read_only_by_default_but_estop_always_works(self):
        self.assertEqual(self.post("/api/ask", {"prompt": "hi"})[0], 403)
        self.assertEqual(self.post("/api/approve", {"id": 1, "approve": True})[0], 403)
        st, _, _ = self.post("/api/estop", {})
        self.assertEqual(st, 200)
        self.assertTrue(self.app.guardian.estopped)

    def test_post_needs_header_and_same_origin(self):
        h = {**self.auth(), "Content-Type": "application/json"}
        self.assertEqual(self.req("POST", "/api/estop", h, "{}")[0], 403)                       # no X-PacMan
        self.assertEqual(self.post("/api/estop", {}, {"Origin": "http://evil.example"})[0], 403)  # cross-origin
        self.assertFalse(self.app.guardian.estopped)

    def test_body_limits_and_bad_json(self):
        h = {**self.auth(), "X-PacMan": "1"}
        self.assertEqual(self.req("POST", "/api/estop", h, "x" * 20000)[0], 413)
        self.assertEqual(self.req("POST", "/api/estop", h, "not json")[0], 400)
        self.assertEqual(self.req("POST", "/api/estop", h, "[1]")[0], 400)

    def test_actions_when_enabled(self):
        self.app.cfg.set("hud.allow_actions", True)
        self.script(self.app, [{"final": "Hello there."}])
        st, _, body = self.post("/api/ask", {"prompt": "hi"})
        self.assertEqual(st, 200)
        self.assertIn("Hello", json.loads(body)["answer"])
        self.assertEqual(self.post("/api/approve", {"id": 999, "approve": True})[0], 200)       # unknown id: ok:false, no crash

    def test_unknown_path_and_only_loopback(self):
        self.assertEqual(self.req("GET", "/etc/passwd", self.auth())[0], 404)
        self.assertEqual(self.hud._srv.server_address[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()

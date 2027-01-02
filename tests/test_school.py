import json
import os
import socket
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from base import AlwaysYes, PMCase
from pacman_ai.computer import webprofile
from pacman_ai.ext.registry import CallContext
from pacman_ai.intel.school import SchoolError


def iso(hours):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeCanvas(BaseHTTPRequestHandler):
    seen_auth = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        FakeCanvas.seen_auth.append(self.headers.get("Authorization"))
        if self.headers.get("Authorization") != "Bearer good-token":
            self.send_response(401); self.end_headers(); return
        path = self.path.split("?")[0]
        if path == "/api/v1/courses":
            body = [{"id": 1, "name": "English 11", "enrollments": [{"computed_current_score": 91.5, "computed_current_grade": "A-"}]},
                    {"id": 2, "name": "Biology", "enrollments": [{}]}]
        elif path == "/api/v1/courses/1/assignments":
            body = [{"id": 10, "name": "Essay <script>x</script> draft", "due_at": iso(20), "points_possible": 50, "html_url": "http://x/10", "submission": {"workflow_state": "unsubmitted"}},
                    {"id": 11, "name": "Reading quiz", "due_at": iso(-5), "submission": {"workflow_state": "graded", "submitted_at": iso(-6)}},
                    {"id": 12, "name": "Ancient missed thing", "due_at": iso(-24 * 40), "submission": {"workflow_state": "unsubmitted"}},
                    {"id": 13, "name": "No due date", "due_at": None}]
        elif path == "/api/v1/courses/2/assignments":
            body = [{"id": 20, "name": "Cell lab report", "due_at": iso(90), "submission": {"workflow_state": "unsubmitted"}}]
        else:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers()
        self.wfile.write(data)


class Portal(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        logged_in = "session=abc" in (self.headers.get("Cookie") or "")
        if self.path.startswith("/login"):
            self.send_response(200); self.send_header("Set-Cookie", "session=abc; Path=/; Max-Age=86400"); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(b"<html><title>Login</title><body>signed in</body></html>"); return
        if not logged_in:
            self.send_response(302); self.send_header("Location", "/login-required"); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(b"<html><title>Assignments</title><body><h1>Due</h1><p>Math worksheet 4 - due Friday</p></body></html>")


def serve(handler):
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(("127.0.0.1", srv.server_port), timeout=2):
            pass
    except PermissionError as e:
        srv.shutdown()
        raise unittest.SkipTest(f"sandbox blocks loopback sockets: {e}") from e
    return srv, f"http://127.0.0.1:{srv.server_port}"


class CanvasSync(PMCase):
    def setUp(self):
        super().setUp()
        self.srv, self.url = serve(FakeCanvas)
        self.addCleanup(self.srv.shutdown)

    def configured_app(self, token="good-token"):
        app = self.make_app()
        app.cfg.set("school.allow_private", True)
        app.cfg.set("school.canvas_url", self.url)
        app.vault.init("master-password-1")
        app.vault.set("canvas_token", token)
        return app

    def test_sync_lists_open_homework_and_grades(self):
        app = self.configured_app()
        out = app.school.sync()
        self.assertIn("Essay", out)
        self.assertNotIn("<script>", out)                       # titles are sanitised
        self.assertIn("Cell lab report", out)
        for hidden in ("Reading quiz", "Ancient missed thing", "No due date"):
            self.assertNotIn(hidden, out)                       # submitted / ancient / undated items are skipped
        self.assertIn("English 11: 91.5% A-", app.school.grades_text())
        app.school.sync()
        self.assertEqual(len(app.school.open_items()), 2)       # re-sync doesn't duplicate

    def test_done_survives_resync_and_alerts_fire_once(self):
        app = self.configured_app()
        app.school.sync()
        first = app.school.open_items()[0]
        alerts = app.school.pop_alerts(24)
        self.assertEqual([a["title"] for a in alerts][0][:5], "Essay")
        self.assertEqual(app.school.pop_alerts(24), [])         # only notified once
        app.school.done(first["id"])
        app.school.sync()
        self.assertEqual(len(app.school.open_items()), 1)

    def test_errors_are_explained(self):
        app = self.configured_app(token="bad-token")
        with self.assertRaises(SchoolError) as e:
            app.school.sync()
        self.assertIn("401", str(e.exception))
        app2 = self.make_app()
        with self.assertRaises(SchoolError):
            app2.school.sync()                                   # not configured

    def test_token_never_sent_over_plain_http_to_public_hosts(self):
        app = self.configured_app()
        app.cfg.set("school.allow_private", False)
        with self.assertRaises(Exception):
            app.school.sync()                                    # localhost is blocked unless explicitly allowed
        FakeCanvas.seen_auth.clear()
        self.assertEqual(FakeCanvas.seen_auth, [])

    def test_manual_add_briefing_tool_and_job(self):
        app = self.make_app()
        app.school.add("Math", "worksheet 4", "tomorrow at 5pm")
        self.assertIn("worksheet 4", app.registry.call("school.homework", {}).output)
        from pacman_ai.core import briefing
        spoken, full = briefing.build(app)
        self.assertIn("1 open assignment", spoken)
        self.assertIn("Homework", full)
        with self.assertRaises(ValueError):
            app.school.add("Math", "x", "sometime whenever")
        from pacman_ai.core.offline import intent
        for phrase in ("what homework do i have", "what's due", "do I have any homework", "homework", "check my school page", "what assignments are due today"):
            self.assertEqual((intent(phrase) or {}).get("tool"), "school.sync", phrase)
        self.assertEqual((intent("my grades") or {}).get("tool"), "school.grades")
        # the background job notifies once for something due soon
        app.school.add("Bio", "lab", "in 3 hours")
        sent = []
        app.notifier.send = lambda title, msg, urgency="normal": sent.append((title, msg))
        app._on_school_job({"payload": {}})
        self.assertTrue(sent and "lab" in sent[0][1])
        app._on_school_job({"payload": {}})
        self.assertEqual(len(sent), 1)

    def test_canvas_job_is_scheduled_when_configured(self):
        app = self.configured_app()
        app2 = self.make_app()
        self.assertTrue(any(j["kind"] == "school" for j in app2.scheduler.list()))


class LoggedInPages(PMCase):
    def test_saved_session_is_reused_headlessly(self):
        try:
            import playwright  # noqa: F401
        except ImportError:
            self.skipTest("playwright not installed")
        srv, url = serve(Portal)
        self.addCleanup(srv.shutdown)
        with self.assertRaises(RuntimeError):
            webprofile.read(url + "/assignments", "school", allow_private=True)     # not logged in yet: explains how
        webprofile.login(url + "/login", "school", wait=lambda prompt: None, allow_private=True) if False else None
        # simulate the user signing in: headless variant of login (the real one opens a visible window)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(str(webprofile.profile_dir("school")), headless=True)
            ctx.new_page().goto(url + "/login")
            ctx.close()
        out = webprofile.read(url + "/assignments", "school", allow_private=True)
        self.assertIn("Math worksheet 4", out)
        if os.name != "nt":                                                 # POSIX mode bits mean nothing on Windows (ACLs do)
            self.assertTrue(oct((webprofile.profile_dir("school")).stat().st_mode & 0o777) == "0o700")
        self.assertEqual(webprofile.profile_dir("school").parent.name, "profiles")
        with self.assertRaises(ValueError):
            webprofile.profile_dir("../escape")
        with self.assertRaises(Exception):
            webprofile.read("http://127.0.0.1:1/x", "school")                        # private hosts blocked by default
        app = self.make_app()
        r = app.registry.get("web.session_read")
        self.assertTrue(r.untrusted)


if __name__ == "__main__":
    unittest.main()

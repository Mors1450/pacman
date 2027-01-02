"""Saved logins in a REAL Edge window (CI-Windows desktop-acceptance): a local login page on 127.0.0.1, the real address
bar read through UI Automation, the real keyboard. Proves (1) the login reaches the page's form when the site matches and
(2) nothing is typed when the saved site is a different one. Real websites on the user's PC stay Unproven."""
import http.server
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

PAGE = (b"<!doctype html><title>Pakman Login Probe</title><form method=post action=/done>"
        b"<input name=u aria-label=Username autofocus><input name=p type=password aria-label=Password>"
        b"<button>Sign in</button></form>")


def _edge():
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if base and p.is_file():
            return str(p)
    return shutil.which("msedge.exe") or ""


@unittest.skipUnless(os.name == "nt" and _edge(), "a real Edge window on Windows")
class RealEdgeLogin(unittest.TestCase):
    def setUp(self):
        got = self.got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(PAGE)

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                got.append(dict(urllib.parse.parse_qsl(body)))
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<!doctype html><title>Pakman Login Done</title>ok")

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.prof = tempfile.mkdtemp(prefix="pm-edge-login-")
        url = f"http://127.0.0.1:{self.srv.server_address[1]}/login"
        self.p = subprocess.Popen([_edge(), f"--user-data-dir={self.prof}", "--no-first-run", "--no-default-browser-check",
                                   "--new-window", url])
        self.addCleanup(self._close)
        from pacman_ai.winapp import desktop_win as d
        self.hwnd, end = 0, time.time() + 60
        while time.time() < end and not self.hwnd:
            self.hwnd = next((h for h, t in d._windows() if "Pakman Login Probe" in t), 0)
            time.sleep(0.5)
        self.assertTrue(self.hwnd, "the Edge window never appeared")
        d.focus_hwnd(self.hwnd)
        time.sleep(1.5)

    def _close(self):
        subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"], capture_output=True)
        time.sleep(1)
        shutil.rmtree(self.prof, True)

    def test_reads_the_real_address_bar(self):
        from pacman_ai.security import logins
        host, end = "", time.time() + 30                   # Chromium builds its UIA tree once a client asks
        while time.time() < end and not host:
            host = logins.address_bar_host(self.hwnd)
            time.sleep(1)
        self.assertEqual(host, "127.0.0.1")
        print(f"\nREAL ADDRESS BAR: UI Automation read {host!r} from Edge's address bar")

    def test_types_into_the_matching_site_and_the_form_receives_it(self):
        from pacman_ai.security import logins
        ok, msg = logins.fill(self.hwnd, "127.0.0.1", "pakman-test-user", "Pm!Probe-2026-pass", True, wait_seconds=30)
        self.assertTrue(ok, msg)
        end = time.time() + 15
        while time.time() < end and not self.got:
            time.sleep(0.25)
        self.assertEqual(self.got, [{"u": "pakman-test-user", "p": "Pm!Probe-2026-pass"}])
        self.assertNotIn("Pm!Probe-2026-pass", msg)
        print(f"\nREAL LOGIN: the page's form received the saved username and password; Pakman said: {msg}")

    def test_wrong_site_types_nothing(self):
        from pacman_ai.security import logins
        ok, msg = logins.fill(self.hwnd, "github.com", "pakman-test-user", "Pm!Probe-2026-pass", True, wait_seconds=8)
        self.assertFalse(ok)
        self.assertIn("127.0.0.1", msg)                     # it says which site is really in front
        time.sleep(2)
        self.assertEqual(self.got, [])                      # nothing was submitted
        from pacman_ai.winapp import uia
        field = next((e for e in uia.elements(self.hwnd, 400).get("elements", [])
                      if e.get("type") == "Edit" and e.get("name") == "Username"), {})
        self.assertFalse(field.get("value"), "something was typed into the username box")
        print(f"\nREAL LOOK-ALIKE REFUSAL: {msg}")


@unittest.skipUnless(os.name == "nt", "the real Windows clipboard")
class RealPrivateClipboard(unittest.TestCase):
    def test_copied_password_skips_history_and_is_wiped(self):
        from pacman_ai.computer import clipboard
        from pacman_ai.security import logins
        from pacman_ai.winapp import desktop_win
        r = desktop_win.clipboard_set_private("Clip!probe-2026")
        self.assertIn("CanIncludeInClipboardHistory", r["formats"])
        self.assertIn("CanUploadToCloudClipboard", r["formats"])
        self.assertEqual(clipboard.get(), "Clip!probe-2026")
        logins.copy_for_a_moment("Clip!probe-2027", 1.5)
        self.assertEqual(clipboard.get(), "Clip!probe-2027")
        time.sleep(3)
        try:
            after = clipboard.get()
        except RuntimeError:
            after = ""
        self.assertNotEqual(after, "Clip!probe-2027")
        print(f"\nREAL PRIVATE CLIPBOARD: formats {r['formats']}; wiped after the timer")


if __name__ == "__main__":
    unittest.main()

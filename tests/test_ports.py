"""Local servers and ports (blueprint 603). The parser runs on a recorded Windows `netstat -ano` sample (labelled); the real
listing and a real stop run on Windows against a server this test starts itself."""
import os
import socket
import subprocess
import sys
import time
import unittest

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.ext.registry import CallContext
from pacman_ai.winapp import ports

NETSTAT = """
Active Connections

  Proto  Local Address          Foreign Address        State           PID
  TCP    0.0.0.0:135            0.0.0.0:0              LISTENING       1100
  TCP    0.0.0.0:3000           0.0.0.0:0              LISTENING       5120
  TCP    127.0.0.1:5173         0.0.0.0:0              LISTENING       6400
  TCP    192.168.1.20:52000     52.1.1.1:443           ESTABLISHED     7000
  TCP    [::]:3000              [::]:0                 LISTENING       5120
  TCP    [::1]:8765             [::]:0                 LISTENING       9000
"""
NAMES = {1100: "svchost.exe", 5120: "node.exe", 6400: "node.exe", 9000: "Pakman.exe"}


class Parse(PMCase):
    def test_listening_rows_exposure_and_dedupe(self):
        rows = ports.listening(NETSTAT, NAMES)
        self.assertEqual([(r["port"], r["process"], r["exposed"]) for r in rows],
                         [(135, "svchost.exe", True), (3000, "node.exe", True), (5173, "node.exe", False), (8765, "Pakman.exe", False)])
        out = ports.describe(None, rows)
        self.assertIn("node.exe:3000", out.split("Open to your network:")[1])
        self.assertNotIn("svchost", out.split("Open to your network:")[1])      # Windows' own service isn't the user's problem
        self.assertEqual(ports.describe(5173, rows), "Port 5173: node.exe (PID 6400) - this PC only")
        self.assertEqual(ports.describe(9999, rows), "Nothing is listening on port 9999.")

    def test_stop_refuses_windows_itself_a_changed_owner_and_verifies(self):
        rows = ports.listening(NETSTAT, NAMES)
        with self.assertRaises(PermissionError):
            ports.stop(135, rows_fn=lambda: ports.owners(135, rows), kill=lambda a: self.fail("killed Windows"))
        with self.assertRaises(PermissionError):
            ports.stop(3000, pid=1, rows_fn=lambda: ports.owners(3000, rows), kill=lambda a: self.fail("killed the wrong PID"))
        calls, state = [], {"up": True}

        def kill(argv):                                              # FAKE taskkill: records the exact argv
            calls.append(argv)
            state["up"] = False
        out = ports.stop(5173, pid=6400, rows_fn=lambda: ports.owners(5173, rows) if state["up"] else [], kill=kill)
        self.assertEqual(calls, [["taskkill", "/PID", "6400"]])
        self.assertIn("Port 5173 is free now", out)
        out = ports.stop(3000, rows_fn=lambda: ports.owners(3000, rows), kill=lambda a: None, wait=0.3)
        self.assertIn("force stop port 3000", out)                     # still listening: said so, never "done"

    def test_phrases(self):
        cases = {"what's running on port 3000": ("ports.list", {"port": "3000"}), "show me the open ports": ("ports.list", {}),
                 "what ports are open": ("ports.list", {}), "stop the server on port 3000": ("ports.stop", {"port": "3000"}),
                 "kill whatever is on port 5000": ("ports.stop", {"port": "5000"}),
                 "force stop port 8080": ("ports.stop", {"port": "8080", "force": "true"}), "free port 5173": ("ports.stop", {"port": "5173"})}
        for q, (tool, args) in cases.items():
            self.assertEqual(offline.intent(q), {"tool": tool, "args": args}, q)


@unittest.skipUnless(os.name == "nt", "netstat -ano, Toolhelp32 and taskkill are Windows")
class RealWindowsPorts(PMCase):
    """CI-Windows: a real child server, really listed, really stopped after a real approval, and the port really freed."""
    def test_list_and_stop_a_real_server(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        child = subprocess.Popen([sys.executable, "-c", f"import http.server as h; h.HTTPServer(('127.0.0.1', {port}), h.BaseHTTPRequestHandler).serve_forever()"])
        try:
            for _ in range(80):
                if ports.owners(port):
                    break
                time.sleep(0.25)
            mine = ports.owners(port)
            self.assertEqual([r["pid"] for r in mine], [child.pid])
            self.assertFalse(mine[0]["exposed"])
            self.assertIn("python", ports.describe(port).lower())
            app = self.make_app()
            yes = AlwaysYes()
            r = app.registry.call("ports.stop", {"port": str(port), "force": "true"}, CallContext(approver=yes))
            self.assertTrue(r.ok, r.output)
            self.assertIn(f"Port {port} is free now", r.output)
            self.assertIn(f"PID {child.pid}", yes.requests[0].reason + yes.requests[0].summary)   # the exact target was shown
            self.assertIsNotNone(child.wait(10))
        finally:
            if child.poll() is None:
                child.kill()


class AppNetwork(PMCase):
    """Blueprint 430 on the recorded netstat sample plus labelled process names."""
    def test_one_apps_connections(self):
        sample = NETSTAT + "  TCP    192.168.1.20:52001     162.159.135.232:443    ESTABLISHED     5120\n" \
                           "  TCP    192.168.1.20:52002     10.9.9.9:443           SYN_SENT        5120\n"
        out = ports.app_network("node", sample, NAMES)
        self.assertIn("node.exe: 2 process(es), 1 open connection(s) to 1 address(es)", out)
        self.assertIn("162.159.135.232", out)
        self.assertIn("stuck trying to connect", out)
        self.assertIn("listening on port(s): 3000, 5173", out)
        self.assertIn("isn't running", ports.app_network("discord", sample, NAMES))
        quiet = ports.app_network("pakman", NETSTAT, NAMES)
        self.assertIn("listening on port(s): 8765", quiet)
        self.assertIn("no open connections right now", quiet)

    def test_phrases(self):
        self.assertEqual(offline.intent("why can't discord connect"), {"tool": "net.app", "args": {"name": "discord"}})
        self.assertEqual(offline.intent("is spotify online"), {"tool": "net.app", "args": {"name": "spotify"}})
        self.assertNotEqual((offline.intent("why isn't my internet working") or {}).get("tool"), "net.app")

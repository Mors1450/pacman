"""Proxy diagnostics (blueprint 431): pure analysis on sample settings (labelled); CI-Windows reads the real registry and netsh."""
import os
import unittest

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.winapp import proxydiag as P


class Analyse(PMCase):
    def test_findings(self):
        self.assertEqual(P.analyse({}, "direct", {}), [])
        found = dict((t, lv) for lv, t in P.analyse({"ProxyEnable": 1, "ProxyServer": "http://user:pw@203.0.113.5:8080"}, "direct",
                                                     {"HTTPS_PROXY": "http://bob:secret@proxy:3128"}))
        text = "\n".join(found)
        self.assertIn("Apps use a proxy: http://***@203.0.113.5:8080", text)
        self.assertNotIn("pw@", text)
        self.assertNotIn("secret", text)
        self.assertIn("Windows services go direct", text)
        self.assertIn("HTTPS_PROXY=http://***@proxy:3128", text)
        local = P.analyse({"ProxyEnable": 1, "ProxyServer": "127.0.0.1:8888"}, "", {})
        self.assertEqual(local[0][0], "info")
        self.assertIn("switched ON but no server", P.analyse({"ProxyEnable": 1}, "", {})[0][1])
        self.assertIn("automatic proxy script", P.analyse({"AutoConfigURL": "http://wpad/x.pac"}, "", {})[0][1])
        self.assertEqual(P.report({}, "direct", {}), "No proxy is set anywhere: apps, Windows services and command-line tools all connect directly.")

    def test_winhttp_parsing(self):
        self.assertEqual(P.winhttp(lambda a: "Current WinHTTP proxy settings:\n\n    Direct access (no proxy server).\n"), "direct")
        self.assertEqual(P.winhttp(lambda a: "    Proxy Server(s) :  proxy.corp:8080\n    Bypass List     :  (none)\n"), "proxy.corp:8080")

    def test_phrases(self):
        for q in ("check my proxy settings", "am i behind a proxy", "what's my proxy"):
            self.assertEqual(offline.intent(q), {"tool": "net.proxy", "args": {}}, q)


@unittest.skipUnless(os.name == "nt", "WinINET registry and netsh are Windows")
class RealWindows(PMCase):
    def test_reads_real_settings(self):
        out = P.report()
        self.assertTrue(out.startswith(("No proxy", "Proxy settings:")))
        self.assertTrue(P.winhttp())                                      # netsh answered and was parsed ("direct" or a server)

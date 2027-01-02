"""'Check my website' (blueprint 420/421): verdicts for up/down/slow, certificate expiry and errors, missing https redirect
and headers; a real local HTTP fetch; a real TLS check of github.com on Windows CI (CI already depends on GitHub)."""
import datetime as dt
import http.server
import os
import threading
import unittest

from pacman_ai.dev import sitecheck as S

TODAY = dt.date(2026, 12, 17)
GOOD_CERT = {"ok": True, "version": "TLSv1.3", "issuer": "Let's Encrypt", "not_after": "Mar  1 12:00:00 2027 GMT"}
ALL_HEADERS = {h: "x" for h in S.HEADERS}


class Verdicts(unittest.TestCase):
    def test_healthy(self):
        out = S.explain("shop.example", ["203.0.113.5"], GOOD_CERT, {"status": 200, "secs": 0.4, "headers": ALL_HEADERS},
                        {"status": 200, "final": "https://shop.example/"}, TODAY)
        self.assertIn("UP: https answered 200", out)
        self.assertIn("74 days left", out)
        self.assertIn("correctly sends visitors to https", out)
        self.assertTrue(out.endswith("Looks healthy."))

    def test_expiring_cert_no_redirect_missing_headers_slow(self):
        cert = dict(GOOD_CERT, not_after="Dec 25 12:00:00 2026 GMT")
        out = S.explain("shop.example", ["203.0.113.5"], cert, {"status": 200, "secs": 4.2, "headers": {}},
                        {"status": 200, "final": "http://shop.example/"}, TODAY)
        for part in ("RENEW IT SOON", "slow - over 3 s", "does NOT redirect", "strict-transport-security", "3 thing(s) to fix"):
            self.assertIn(part, out)

    def test_bad_cert_and_down_and_no_dns(self):
        out = S.explain("x.example", ["203.0.113.9"], {"ok": False, "error": "certificate has expired"},
                        {"status": 0, "error": "timed out"}, {"status": 0}, TODAY)
        self.assertIn("DOWN over https: timed out", out)
        self.assertIn("certificate PROBLEM: certificate has expired", out)
        self.assertIn("doesn't exist in DNS", S.explain("nope.example", [], {}, {}, {}, TODAY))

    def test_host_of(self):
        self.assertEqual(S.host_of("https://Shop.Example.com/path?q=1"), "shop.example.com")
        self.assertEqual(S.host_of("example.com"), "example.com")
        with self.assertRaises(ValueError):
            S.host_of("not a site")


class RealLocalFetch(unittest.TestCase):
    def test_fetch_reads_status_and_headers_from_a_local_server(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(b"hi")

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        r = S.fetch(f"http://127.0.0.1:{srv.server_port}/")
        self.assertEqual(r["status"], 200)
        self.assertEqual(r["headers"].get("x-content-type-options"), "nosniff")


@unittest.skipUnless(os.name == "nt" and os.environ.get("GITHUB_ACTIONS"), "real TLS check against github.com on Windows CI")
class RealTls(unittest.TestCase):
    def test_github_certificate(self):
        out = S.check("github.com")
        self.assertIn("HTTPS certificate is valid", out)
        self.assertIn("UP: https answered 200", out)


if __name__ == "__main__":
    unittest.main()

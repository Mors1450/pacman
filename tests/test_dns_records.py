"""Blueprint 427: DNS records beyond A/AAAA through Windows' own resolver. MOCK PowerShell runner for the logic (labelled);
the real Resolve-DnsName answers on Windows."""
import base64
import json
import os
import types
import unittest

from base import PMCase

from pacman_ai.core import offline
from pacman_ai.winapp import dnsrecords as D
from pacman_ai.winapp import winps


def runner(answers):
    seen = []

    def run(argv, **kw):                                   # MOCK PowerShell: returns canned Resolve-DnsName results
        a = json.loads(base64.b64decode(kw["env"][winps.ENV]).decode("utf-8"))
        seen.append(a)
        out = answers.get(a["type"], {"ok": False, "error": "DNS name does not exist"})
        return types.SimpleNamespace(stdout=json.dumps(out), stderr="", returncode=0)
    return run, seen


class Logic(PMCase):
    def test_all_types_and_description(self):
        self.make_app()
        run, seen = runner({"MX": {"ok": True, "records": [{"type": "MX", "name": "example.com", "ttl": 300, "value": "10 mail.example.com"}]},
                            "TXT": {"ok": True, "records": {"type": "TXT", "name": "example.com", "ttl": 60, "value": "v=spf1 -all"}},
                            "NS": {"ok": False, "error": "timeout talking to the server"}})
        res = D.lookup("https://Example.com/path", runner=run)
        self.assertEqual(res["domain"], "example.com")
        self.assertEqual({a["type"] for a in seen}, {"A", "AAAA", "MX", "TXT", "NS", "CNAME", "CAA"})
        self.assertTrue(all(a["name"] == "example.com" for a in seen))          # passed as data, not inside the script
        out = D.describe(res)
        self.assertIn("MX    10 mail.example.com", out)
        self.assertIn("TXT   v=spf1 -all", out)
        self.assertIn("Couldn't read: NS (timeout", out)
        self.assertNotIn("CNAME", out.split("Couldn't")[0])                    # 'does not exist' is just no record

    def test_refusals(self):
        app = self.make_app()
        for bad in ("not a domain", "a;b.com", "-x.com", "x" * 300 + ".com", "localhost"):
            with self.assertRaises(ValueError):
                D.lookup(bad, runner=runner({})[0])
        with self.assertRaises(ValueError):
            D.lookup("example.com", "BOGUS", runner=runner({})[0])
        app.cfg.set("web.blocked_domains", "example.com")
        with self.assertRaises(ValueError) as e:
            D.lookup("mail.example.com", runner=runner({})[0])
        self.assertIn("blocked by your website rules", str(e.exception))
        self.assertNotIn("$A.name", D.PS.replace("[string]$A.name", ""))         # the only use is the typed parameter

    def test_routing_and_tool(self):
        app = self.make_app()
        self.assertEqual(offline.intent("what are the mx records for gmail.com"),
                         {"tool": "net.dns", "args": {"domain": "gmail.com", "type": "MX"}})
        self.assertEqual(offline.intent("nslookup example.com")["tool"], "net.dns")
        t = app.registry.get("net.dns")
        self.assertEqual(t.risk, 1)
        self.assertTrue(t.untrusted)


@unittest.skipUnless(os.name == "nt", "Windows' own resolver")
class RealResolver(unittest.TestCase):
    def test_real_lookup(self):
        res = D.lookup("microsoft.com", "MX")
        if not res["records"] and res["errors"]:
            self.skipTest(f"DNS not reachable from this runner: {res['errors']}")
        self.assertTrue(any(r["type"] == "MX" for r in res["records"]), res)
        print(f"\nREAL DNS: {D.describe(res).splitlines()[1].strip()}")

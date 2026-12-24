"""File-hash reputation (blueprint 425). Fake service replies shaped like CIRCL hashlookup and VirusTotal v3; RealCircl asks
the real CIRCL service from the Windows CI runner with a well-known file hash."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.ext.registry import CallContext
from pacman_ai.security import hashrep

EICAR_MD5 = "44d88612fea8a8f36de82e1278abb02f"


class Vault:
    def __init__(self, **kv):
        self.kv = kv

    def get(self, k):
        return self.kv.get(k, "")


def vt_reply(malicious, suspicious=0, harmless=0, undetected=60):
    results = {f"Engine{i}": {"category": "malicious"} for i in range(malicious)}
    return 200, {"data": {"attributes": {
        "last_analysis_stats": {"malicious": malicious, "suspicious": suspicious, "harmless": harmless, "undetected": undetected},
        "meaningful_name": "eicar.com", "popular_threat_classification": {"suggested_threat_label": "virus.eicar/test"} if malicious else {},
        "last_analysis_results": results}}}


class Http:
    def __init__(self, circl=(404, {}), vt=(404, {})):
        self.circl, self.vt, self.calls = circl, vt, []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        reply = self.circl if "circl" in url else self.vt
        if isinstance(reply, Exception):
            raise reply
        return reply


class Reputation(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_only_the_hash_is_sent(self):
        f = self.dir / "My Secret Tax Return.pdf"
        f.write_bytes(b"%PDF-1.4 private")
        http = Http()
        out = hashrep.check(str(f), Vault(virustotal_api_key="K"), http)
        import hashlib
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        self.assertEqual(len(http.calls), 2)
        for url, headers in http.calls:
            self.assertTrue(url.endswith(digest), url)
            self.assertNotIn("Secret", url)
            self.assertNotIn("Tax", str(headers))
        self.assertEqual(http.calls[1][1], {"x-apikey": "K"})
        self.assertIn("Only the hash was sent", out)

    def test_unknown_is_never_safe(self):
        out = hashrep.check("a" * 64, Vault(), Http())
        self.assertIn("UNKNOWN", out)
        self.assertIn("NOT the same as safe", out)
        self.assertIn("VirusTotal: not checked", out)

    def test_verdicts(self):
        bad = hashrep.check(EICAR_MD5, Vault(virustotal_api_key="K"), Http(vt=vt_reply(55)))
        self.assertIn("LIKELY MALICIOUS", bad)
        self.assertIn("55 of 115 engines say malicious, 0 suspicious (virus.eicar/test)", bad)
        one = hashrep.check(EICAR_MD5, Vault(virustotal_api_key="K"), Http(vt=vt_reply(1)))
        self.assertIn("CAUTION: 1 engine flags it", one)
        self.assertIn("false positives", one)
        clean = hashrep.check(EICAR_MD5, Vault(virustotal_api_key="K"), Http(vt=vt_reply(0, harmless=5)))
        self.assertIn("No engine flags it (65 checked). That's reassuring, not proof", clean)
        good = hashrep.check("b" * 40, Vault(), Http(circl=(200, {"FileName": "notepad.exe", "ProductName": "Windows 10",
                                                                  "source": "NSRL", "hashlookup:trust": 100})))
        self.assertIn("listed as notepad.exe from Windows 10", good)
        self.assertIn("KNOWN GOOD", good)
        # an engine detection outweighs a known-good listing
        mixed = hashrep.check(EICAR_MD5, Vault(virustotal_api_key="K"),
                              Http(circl=(200, {"FileName": "x.exe"}), vt=vt_reply(12)))
        self.assertIn("LIKELY MALICIOUS", mixed)

    def test_service_problems_reported(self):
        out = hashrep.check("c" * 64, Vault(virustotal_api_key="BAD"),
                            Http(circl=hashrep.RepError("couldn't reach the service: timed out"),
                                 vt=hashrep.RepError("the service refused the API key (check it in the Vault)")))
        self.assertIn("CIRCL hashlookup: couldn't reach the service", out)
        self.assertIn("VirusTotal: the service refused the API key", out)
        self.assertIn("No service answered", out)
        self.assertNotIn("UNKNOWN", out)

    def test_bad_input(self):
        self.assertIn("isn't an MD5, SHA-1 or SHA-256", hashrep.check("abc123", Vault(), Http()))
        self.assertIn("no file at", hashrep.check(str(self.dir / "missing.exe"), Vault(), Http()))
        self.assertIn("isn't an MD5", hashrep.check("", Vault(), Http()))

    def test_routing(self):
        for text, target in (("is 44d88612fea8a8f36de82e1278abb02f malware", EICAR_MD5),
                             ("check the reputation of C:\\Users\\Me\\Downloads\\setup.exe", "C:\\Users\\Me\\Downloads\\setup.exe"),
                             ("virustotal setup.exe", "setup.exe")):
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), ("file.reputation", {"target": target}), text)
        self.assertEqual(offline.intent("is setup.exe safe")["tool"], "file.check")     # the local check stays the default


class Registered(PMCase):
    def test_tool_is_low_risk_and_untrusted(self):
        app = self.make_app()
        t = app.registry.get("file.reputation")
        self.assertTrue(t.untrusted)
        self.assertEqual(t.risk({"target": EICAR_MD5})[0], 1)
        import unittest.mock as m
        with m.patch.object(hashrep, "_http_json", return_value=(404, {})):
            r = app.registry.call("file.reputation", {"target": EICAR_MD5}, CallContext(approver=AlwaysYes()))
        self.assertTrue(r.ok, r.output)
        self.assertIn("UNKNOWN", r.output)


@unittest.skipUnless(os.name == "nt" and os.environ.get("CI"), "live lookup runs on the Windows CI runner")
class RealCircl(unittest.TestCase):
    def test_real_lookup(self):
        r = hashrep.circl("d41d8cd98f00b204e9800998ecf8427e")      # MD5 of the empty file: in NSRL
        self.assertTrue(r["listed"], r)
        miss = hashrep.circl("0" * 63 + "1")
        self.assertFalse(miss["listed"])
        print(f"\nREAL CIRCL: empty-file MD5 listed as {r.get('name') or 'a known file'}; a made-up hash is not listed")


if __name__ == "__main__":
    unittest.main()

"""Public IP, RDAP and approximate IP location (blueprint 421, 423).

Unit tests use replies shaped like real RDAP/ipinfo responses (trimmed); RealNetwork asks the real services from the CI
runner. A person's name, address or phone must never come out, and a location is always labelled approximate.
"""
import json
import os
import unittest

from pacman_ai.core import offline
from pacman_ai.intel import netlookup as nl

ARIN_IP = {
    "handle": "NET-8-8-8-0-2", "name": "GOGL", "startAddress": "8.8.8.0", "endAddress": "8.8.8.255", "type": "DIRECT ALLOCATION",
    "port43": "whois.arin.net",
    "events": [{"eventAction": "registration", "eventDate": "2023-12-28T17:24:33-05:00"},
               {"eventAction": "last changed", "eventDate": "2023-12-28T17:24:56-05:00"}],
    "entities": [
        {"roles": ["registrant"], "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Google LLC"],
                                                           ["adr", {"label": "1600 Amphitheatre Parkway"}, "text", ["", "", "", "", "", "", ""]],
                                                           ["kind", {}, "text", "org"]]],
         "entities": [{"roles": ["abuse"], "vcardArray": ["vcard", [["fn", {}, "text", "Abuse"], ["kind", {}, "text", "group"],
                                                                    ["email", {}, "text", "network-abuse@google.com"],
                                                                    ["tel", {}, "text", "+1-650-253-0000"]]]}]},
    ],
}
SMALL_NET = {   # a tiny assignment registered to a person: their name, address and phone must not be shown
    "handle": "NET-1", "name": "CUST-123", "startAddress": "5.10.20.24", "endAddress": "5.10.20.31", "country": "US",
    "entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Jane Q Example"],
                                                                    ["kind", {}, "text", "individual"],
                                                                    ["adr", {}, "text", ["", "", "12 Elm St", "Town", "", "", ""]],
                                                                    ["tel", {}, "text", "+1-555-0100"]]]},
                 {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "John Nokind"]]]}],
}
DOMAIN = {
    "ldhName": "EXAMPLE.COM", "status": ["client delete prohibited", "client transfer prohibited"],
    "events": [{"eventAction": "registration", "eventDate": "1995-08-14T04:00:00Z"},
               {"eventAction": "expiration", "eventDate": "2026-08-13T04:00:00Z"}],
    "nameservers": [{"ldhName": "A.IANA-SERVERS.NET"}, {"ldhName": "B.IANA-SERVERS.NET"}],
    "secureDNS": {"delegationSigned": True},
    "entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "RESERVED-Internet Assigned Numbers Authority"]]],
                  "publicIds": [{"type": "IANA Registrar ID", "identifier": "376"}]},
                 {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Private Person"], ["kind", {}, "text", "individual"]]]}],
}
ASN = {"handle": "AS13335", "name": "CLOUDFLARENET",
       "entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Cloudflare, Inc."], ["kind", {}, "text", "org"]]]}],
       "events": [{"eventAction": "registration", "eventDate": "2010-07-14T18:35:57-04:00"}]}
GEO = {"ip": "8.8.8.8", "hostname": "dns.google", "city": "Mountain View", "region": "California", "country": "US",
       "loc": "37.4056,-122.0775", "org": "AS15169 Google LLC", "postal": "94043", "timezone": "America/Los_Angeles", "anycast": True}


def fake(routes):
    calls = []

    def get(url):
        calls.append(url)
        for key, body in routes.items():
            if key in url:
                if isinstance(body, Exception):
                    raise body
                return json.dumps(body) if not isinstance(body, str) else body
        raise nl.LookupError_("the registry has no record for that")
    get.calls = calls
    return get


class Lookups(unittest.TestCase):
    def test_ip_report(self):
        get = fake({"rdap.org/ip/8.8.8.8": ARIN_IP, "ipinfo.io/8.8.8.8/json": GEO})
        out = nl.report_ip("8.8.8.8", get)
        self.assertIn("Approximate area: Mountain View, California, US (anycast", out)
        self.assertIn("Network: Google LLC (AS15169)", out)
        self.assertIn("GOGL 8.8.8.0 - 8.8.8.255, held by Google LLC", out)
        self.assertIn("Abuse contact: network-abuse@google.com", out)
        self.assertIn("not anyone's precise location", out)
        for leak in ("37.4056", "-122.0775", "94043", "1600 Amphitheatre", "650-253"):
            self.assertNotIn(leak, out)                                # no coordinates, postcode, street or phone

    def test_people_never_named(self):
        get = fake({"rdap.org/ip/5.10.20.30": SMALL_NET, "ipinfo.io": {"ip": "5.10.20.30", "country": "US", "org": ""}})
        r = nl.rdap_ip("5.10.20.30", get)
        self.assertEqual(r["owner"], "")
        out = nl.report_ip("5.10.20.30", get)
        for leak in ("Jane", "John", "Elm St", "555-0100"):
            self.assertNotIn(leak, out)
        d = nl.report_domain("example.com", fake({"rdap.org/domain/example.com": DOMAIN}))
        self.assertNotIn("Private Person", d)

    def test_domain_and_asn(self):
        d = nl.report_domain("https://Example.com/path", fake({"rdap.org/domain/example.com": DOMAIN}))
        self.assertIn("example.com:", d)
        self.assertIn("Registered: 1995-08-14", d)
        self.assertIn("Expires: 2026-08-13", d)
        self.assertIn("a.iana-servers.net, b.iana-servers.net", d)
        self.assertIn("DNSSEC: signed", d)
        self.assertIn("Registrant personal details are not shown", d)
        a = nl.report_asn("as 13335", fake({"rdap.org/autnum/13335": ASN}))
        self.assertEqual(a, "AS13335: CLOUDFLARENET, held by Cloudflare, Inc., registered 2010-07-14.")

    def test_private_and_bad_input_never_sent(self):
        get = fake({})
        for ip in ("192.168.1.1", "10.0.0.1", "127.0.0.1", "fe80::1", "169.254.1.1", "100.64.0.1", "::1"):
            self.assertIn("no public record", nl.report_ip(ip, get), ip)
        self.assertIn("isn't an IP address", nl.report_ip("8.8.8.8; rm", get))
        self.assertIn("doesn't look like a domain", nl.report_domain("not a domain", get))
        self.assertIn("isn't an AS number", nl.report_asn("ASX", get))
        self.assertEqual(get.calls, [])                               # nothing left the PC

    def test_my_public_ip(self):
        get = fake({"api.ipify.org": {"ip": "8.8.8.8"}, "rdap.org/ip/8.8.8.8": ARIN_IP, "ipinfo.io/8.8.8.8/json": GEO})
        out = nl.report_ip("", get)
        self.assertTrue(out.startswith("Your public IP: 8.8.8.8"))
        self.assertIn("api.ipify.org", get.calls[0])
        bad = fake({"api.ipify.org": {"ip": "10.1.2.3"}})            # a proxy answering with a private address
        self.assertIn("no public record", nl.report_ip("", bad))

    def test_partial_failures_are_reported(self):
        get = fake({"rdap.org/ip/8.8.8.8": ARIN_IP, "ipinfo.io": nl.LookupError_("the lookup service is rate-limiting")})
        out = nl.report_ip("8.8.8.8", get)
        self.assertIn("Location lookup failed: the lookup service is rate-limiting", out)
        self.assertIn("held by Google LLC", out)
        self.assertIn("Couldn't look up", nl.report_domain("nosuch.example", fake({"rdap.org/domain": "<html>oops"})))

    def test_routing(self):
        cases = {"what's my public ip": ("net.public_ip", {}), "who owns 8.8.8.8": ("ip.info", {"ip": "8.8.8.8"}),
                 "whois example.com": ("domain.info", {"domain": "example.com"}),
                 "when does github.com expire": ("domain.info", {"domain": "github.com"}),
                 "who runs AS13335": ("asn.info", {"asn": "AS13335"}), "what's my ip": ("net.ip", {})}
        for text, (tool, args) in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)


@unittest.skipUnless(os.name == "nt" and os.environ.get("CI"), "live lookups run on the Windows CI runner")
class RealNetwork(unittest.TestCase):
    def _live(self, fn, *a):
        """A public registry that doesn't answer even after Pakman's one retry is an outage, not a Pakman bug: skip,
        saying so (CI-Windows run 51936208082: rdap.org timed out). Any other error still fails the test."""
        try:
            return fn(*a)
        except nl.LookupError_ as e:
            if str(e).startswith("could not reach"):
                self.skipTest(f"public RDAP service unreachable: {e}")
            raise

    def test_real_rdap(self):
        r = self._live(nl.rdap_ip, "8.8.8.8")
        self.assertIn("Google", r["owner"])
        d = self._live(nl.rdap_domain, "example.com")
        self.assertTrue(d["nameservers"])
        self.assertTrue(d["created"].startswith("1995"))
        a = self._live(nl.rdap_asn, "AS13335")
        self.assertIn("CLOUDFLARE", a["name"].upper())
        print(f"\nREAL RDAP: 8.8.8.8 held by {r['owner']}; example.com created {d['created']}, ns {d['nameservers'][:2]}; "
              f"{a['asn']} {a['name']}")

    def test_real_public_ip_and_location(self):
        ip = nl.my_public_ip()
        try:
            loc = nl.approx_location("8.8.8.8")
        except nl.LookupError_ as e:
            if "rate-limiting" in str(e):
                self.skipTest("ipinfo.io rate-limited the shared CI address")
            raise
        self.assertEqual(loc["asn"], "AS15169")
        print(f"\nREAL PUBLIC IP: runner has a public address ({ip.split('.')[0]}.x.x.x); 8.8.8.8 -> {loc['country']} {loc['asn']}")


if __name__ == "__main__":
    unittest.main()


class RetryOnce(unittest.TestCase):
    """A read-only lookup that times out is tried once more; other errors and a second timeout are not retried. MOCK fetch."""
    def test_timeout_retried_once(self):
        from unittest import mock
        from pacman_ai.computer import web
        calls = []

        def fetch(url, timeout=12):
            calls.append(url)
            if len(calls) == 1:
                raise web.WebError(f"could not reach {url}: The read operation timed out")
            return url, 200, {}, '{"ok": 1}'
        with mock.patch.object(web, "fetch", fetch):
            self.assertEqual(nl._get_json("https://rdap.example/x"), {"ok": 1})
        self.assertEqual(len(calls), 2)

    def test_no_endless_retry_and_no_retry_for_other_errors(self):
        from unittest import mock
        from pacman_ai.computer import web
        calls = []

        def slow(url, timeout=12):
            calls.append(url)
            raise web.WebError(f"could not reach {url}: timed out")
        with mock.patch.object(web, "fetch", slow), self.assertRaises(nl.LookupError_):
            nl._get_json("https://rdap.example/x")
        self.assertEqual(len(calls), 2)
        calls.clear()

        def missing(url, timeout=12):
            calls.append(url)
            raise web.WebError("HTTP 404")
        with mock.patch.object(web, "fetch", missing), self.assertRaises(nl.LookupError_) as e:
            nl._get_json("https://rdap.example/x")
        self.assertEqual(len(calls), 1)
        self.assertIn("no record", str(e.exception))

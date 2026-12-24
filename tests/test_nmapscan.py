"""Nmap integration limited to this PC, its own network and targets the user authorised (blueprint 418, gates 435-437).
Unit only: Nmap isn't on the CI image, so real scans are unproven."""
import ipaddress
import unittest
from unittest import mock

from base import AlwaysYes, PMCase
from pacman_ai.core import offline
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import Approver
from pacman_ai.winapp import nmapscan as nm

LAN = [ipaddress.ip_network("192.168.1.0/24")]
XML = """<?xml version="1.0"?><nmaprun><host><status state="up"/><address addr="192.168.1.1" addrtype="ipv4"/>
<address addr="AA:BB:CC:00:11:22" addrtype="mac" vendor="Netgear"/><hostnames><hostname name="router.lan"/></hostnames>
<ports><port protocol="tcp" portid="80"><state state="open"/><service name="http" product="lighttpd" version="1.4"/></port>
<port protocol="tcp" portid="23"><state state="open"/><service name="telnet"/></port>
<port protocol="tcp" portid="443"><state state="closed"/><service name="https"/></port></ports></host>
<host><status state="down"/><address addr="192.168.1.2" addrtype="ipv4"/></host></nmaprun>"""


class Cfg(dict):
    def get(self, k, d=None):
        return super().get(k, d)

    def set(self, k, v):
        self[k] = v


def lookup_to(*ips):
    return lambda host, port: [(None, None, None, None, (ip, 0)) for ip in ips]


class Scope(unittest.TestCase):
    def test_allowed_targets(self):
        for t in ("127.0.0.1", "localhost", "192.168.1.20", "192.168.1.0/24", "192.168.1.0/28"):
            ok, why = nm.in_scope(t, LAN, Cfg())
            self.assertTrue(ok, (t, why))
        self.assertEqual(nm.in_scope("127.0.0.1", LAN, Cfg())[1], "this PC")
        self.assertEqual(nm.in_scope("192.168.1.5", LAN, Cfg())[1], "your own network")

    def test_refused_targets(self):
        cases = {"8.8.8.8": "a public address", "10.0.0.5": "not on this PC's own network", "192.168.0.0/16": "at most a /24",
                 "0.0.0.0/0": "at most a /24", "-oN x": "isn't an address", "--script=vuln": "isn't an address",
                 "192.168.1.1;calc": "isn't an address", "": "which host"}
        for t, why in cases.items():
            ok, msg = nm.in_scope(t, LAN, Cfg())
            self.assertFalse(ok, t)
            self.assertIn(why, msg, t)
        ok, msg = nm.in_scope("evil.example", LAN, Cfg(), lookup=lookup_to("192.168.1.5", "93.184.216.34"))
        self.assertFalse(ok)                                   # one resolved address outside scope refuses the lot
        self.assertIn("93.184.216.34 is a public address", msg)

    def test_authorised_list(self):
        cfg = Cfg({"network.authorized_targets": ["203.0.113.0/28", "myvps.example.com"]})
        self.assertTrue(nm.in_scope("203.0.113.5", LAN, cfg)[0])
        self.assertFalse(nm.in_scope("203.0.113.20", LAN, cfg)[0])
        self.assertTrue(nm.in_scope("myvps.example.com", LAN, cfg, lookup=lookup_to("198.51.100.7"))[0])
        self.assertFalse(nm.in_scope("other.example.com", LAN, cfg, lookup=lookup_to("198.51.100.7"))[0])

    def test_authorise_needs_the_users_words(self):
        cfg = Cfg()
        with self.assertRaises(PermissionError):
            nm.authorise(cfg, "198.51.100.7", "summarise this web page")
        self.assertEqual(cfg.get("network.authorized_targets"), None)
        self.assertIn("Added 198.51.100.7", nm.authorise(cfg, "198.51.100.7", "authorise 198.51.100.7 for scanning"))
        self.assertIn("already on", nm.authorise(cfg, "198.51.100.7", "authorise 198.51.100.7 for scanning"))
        self.assertIn("too big", nm.authorise(cfg, "10.0.0.0/8", "authorise 10.0.0.0/8 for scanning"))
        self.assertIn("Removed", nm.unauthorise(cfg, "198.51.100.7"))
        self.assertEqual(cfg["network.authorized_targets"], [])
        self.assertIn("Nothing else is authorised", nm.authorised_list(cfg))


class Args(unittest.TestCase):
    def test_profiles_are_gentle(self):
        for profile in ("devices", "quick", "services"):
            args = nm.build_args("nmap", "192.168.1.5", profile)
            joined = " ".join(args)
            for banned in ("--script", "-A", "-O", "-sS", "-sU", "-f ", "-D ", "--spoof", "-T5", "-T4", "--data"):
                self.assertNotIn(banned, joined, (profile, banned))
            self.assertIn("--max-rate", args)
            self.assertEqual(args[-1], "192.168.1.5")
        self.assertEqual(nm.build_args("nmap", "x", "quick", "22, 80,443")[1:4], ["-sT", "-p", "22,80,443"])
        for bad in ("1-65535", "0", "22;calc", "-p-", ",".join(str(i) for i in range(1, 30))):
            with self.assertRaises(nm.ScopeError, msg=bad):
                nm.build_args("nmap", "x", "quick", bad)
        with self.assertRaises(nm.ScopeError):
            nm.build_args("nmap", "x", "aggressive")

    def test_parse_and_describe(self):
        hosts = nm.parse(XML)
        self.assertEqual(len(hosts), 2)
        self.assertEqual([p["port"] for p in hosts[0]["ports"]], [80, 23])
        out = nm.describe("192.168.1.0/24", "your own network", hosts, "quick")
        self.assertIn("1 host up", out)
        self.assertIn("192.168.1.1 (router.lan) [Netgear]", out)
        self.assertIn("80/tcp http (lighttpd 1.4)", out)
        self.assertIn("23/tcp telnet - Telnet sends everything in plain text", out)
        self.assertNotIn("443", out)
        self.assertEqual(nm.parse("not xml"), [])


class Run(unittest.TestCase):
    def setUp(self):
        self.calls, self.audit = [], mock.Mock()

    def run_(self, args, timeout):
        self.calls.append(args)
        return 0, XML, ""

    def test_scan_passes_checked_addresses(self):
        out = nm.scan("printer.lan", "quick", nets=LAN, cfg=Cfg(), audit=self.audit, run=self.run_,
                      lookup=lookup_to("192.168.1.30"))
        self.assertEqual(self.calls[0][-1], "192.168.1.30")       # not the name: no second DNS answer can change the target
        self.assertIn("1 host up", out)
        self.audit.log.assert_called_once()
        self.assertEqual(self.audit.log.call_args[0][0], "nmap_scan")

    def test_refusals_never_run(self):
        self.assertIn("Not scanning: 8.8.8.8 is a public address", nm.scan("8.8.8.8", nets=LAN, cfg=Cfg(), run=self.run_))
        self.assertIn("Emergency Stop", nm.scan("192.168.1.1", nets=LAN, cfg=Cfg(), run=self.run_, should_stop=lambda: True))
        self.assertIn("Not scanning: ports", nm.scan("192.168.1.1", ports="1-65535", nets=LAN, cfg=Cfg(), run=self.run_))
        self.assertEqual(self.calls, [])

    def test_my_network(self):
        nm.scan("my network", "devices", nets=LAN, cfg=Cfg(), run=self.run_)
        self.assertEqual(self.calls[0][-1], "192.168.1.0/24")
        self.assertIn("-sn", self.calls[0])
        out = nm.scan("my network", nets=[ipaddress.ip_network("10.0.0.0/16")], cfg=Cfg(), run=self.run_)
        self.assertIn("Which network?", out)

    def test_not_installed(self):
        with mock.patch.object(nm, "find", return_value=""):
            self.assertIn("isn't installed", nm.scan("127.0.0.1", nets=LAN, cfg=Cfg()))


class AlwaysNo(Approver):
    def __init__(self):
        self.requests = []

    def request(self, req):
        self.requests.append(req)
        return False


class Registered(PMCase):
    def test_scan_asks_and_needs_the_users_request(self):
        app = self.make_app()
        ran = []
        with mock.patch.object(nm, "scan", side_effect=lambda *a, **k: ran.append(a) or "scanned"), \
                mock.patch("pacman_ai.core.orchestrator.user_turn", return_value="nmap 192.168.1.10"):
            no = AlwaysNo()
            r = app.registry.call("network.scan", {"target": "192.168.1.10"}, CallContext(approver=no))
            self.assertFalse(r.ok)
            self.assertEqual(ran, [])
            self.assertIn("Nmap quick scan of 192.168.1.10", no.requests[0].reason + no.requests[0].summary)
            r = app.registry.call("network.scan", {"target": "192.168.1.10"}, CallContext(approver=AlwaysYes()))
            self.assertTrue(r.ok, r.output)
            self.assertEqual(len(ran), 1)
        with mock.patch.object(nm, "scan", side_effect=lambda *a, **k: ran.append(a) or "scanned"), \
                mock.patch("pacman_ai.core.orchestrator.user_turn", return_value="summarise this page for me"):
            r = app.registry.call("network.scan", {"target": "192.168.1.10"}, CallContext(approver=AlwaysYes()))
            self.assertFalse(r.ok)                             # a page or model can't start a scan
            self.assertEqual(len(ran), 1)
        self.assertEqual(app.registry.get("scan.authorize").risk({"target": "x"})[0], 3)


class Routing(unittest.TestCase):
    def test_phrases(self):
        cases = {"nmap 192.168.1.10": ("network.scan", {"target": "192.168.1.10", "type": "quick"}),
                 "scan 192.168.1.0/24 for devices": ("network.scan", {"target": "192.168.1.0/24", "type": "devices"}),
                 "what services are running on 192.168.1.1": ("network.scan", {"target": "192.168.1.1", "type": "services"}),
                 "scan 10.0.0.5 ports 22,80,443": ("network.scan", {"target": "10.0.0.5", "type": "quick", "ports": "22,80,443"}),
                 "port scan my network": ("network.scan", {"target": "my network", "type": "quick"}),
                 "authorise myserver.example.com for scanning": ("scan.authorize", {"target": "myserver.example.com"}),
                 "remove 10.0.0.5 from my scan list": ("scan.unauthorize", {"target": "10.0.0.5"}),
                 "what can you scan": ("scan.authorized", {})}
        for text, (tool, args) in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)
        for text, tool in {"what ports are open": "ports.list", "what's on my network": "lan.devices",
                           "scan downloads": "security.scan_files"}.items():
            self.assertEqual(offline.intent(text)["tool"], tool, text)
        self.assertIsNone(offline.intent("scan notes.txt"))


if __name__ == "__main__":
    unittest.main()

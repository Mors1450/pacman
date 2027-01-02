"""Packet-capture reading, Wireshark filter helper and tshark integration (blueprint 414, 415, 429).

The synthetic captures are built byte by byte here (classic pcap in both byte orders and nanosecond form, pcapng, loopback and
raw-IP link types). RealWindowsCapture captures with Windows' own pktmon on the CI runner (admin there), converts to pcapng
with `pktmon etl2pcap` and checks the reader against a file Windows wrote.
"""
import ctypes
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path

from base import AlwaysYes, PMCase
from pacman_ai.ext.registry import CallContext
from pacman_ai.security.approvals import Approver
from pacman_ai.winapp import pcapread, tshark, wsfilter


# ------------------------------------------------------------------ packet builders
def _csum(_b):
    return 0                                           # the reader doesn't check checksums


def eth(payload, etype=0x0800, src=b"\x02\x00\x00\x00\x00\x01", dst=b"\x02\x00\x00\x00\x00\x02", vlan=None):
    tag = struct.pack("!HH", 0x8100, vlan) if vlan is not None else b""
    return dst + src + tag + struct.pack("!H", etype) + payload


def ipv4(src, dst, proto, payload, frag=0):
    total = 20 + len(payload)
    return struct.pack("!BBHHHBBH4s4s", 0x45, 0, total, 1, frag, 64, proto, 0, socket.inet_aton(src), socket.inet_aton(dst)) + payload


def ipv6(src, dst, nh, payload):
    return struct.pack("!IHBB16s16s", 0x60000000, len(payload), nh, 64, socket.inet_pton(socket.AF_INET6, src),
                       socket.inet_pton(socket.AF_INET6, dst)) + payload


def udp(sport, dport, payload):
    return struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload


def tcp(sport, dport, payload=b"", seq=1000, flags=0x18):
    return struct.pack("!HHIIHHHH", sport, dport, seq, 0, (5 << 12) | flags, 65535, 0, 0) + payload


def dns_name(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"


def dns_query(name, qid=1, qtype=1):
    return struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + dns_name(name) + struct.pack("!HH", qtype, 1)


def dns_answer(name, ip=None, rcode=0, qid=1):
    an = 1 if ip else 0
    body = struct.pack("!HHHHHH", qid, 0x8180 | rcode, 1, an, 0, 0) + dns_name(name) + struct.pack("!HH", 1, 1)
    if ip:
        body += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(ip)
    return body


def dhcp(msg_type, server=None, yours="0.0.0.0", hostname=None):
    b = bytearray(240)
    b[0] = 1 if msg_type in (1, 3) else 2
    b[16:20] = socket.inet_aton(yours)
    b[236:240] = b"\x63\x82\x53\x63"
    opts = bytes([53, 1, msg_type])
    if server:
        opts += bytes([54, 4]) + socket.inet_aton(server)
    if hostname:
        opts += bytes([12, len(hostname)]) + hostname.encode()
    return bytes(b) + opts + b"\xff"


def client_hello(sni):
    name = sni.encode()
    sni_ext = struct.pack("!HHHBH", 0, len(name) + 5, len(name) + 3, 0, len(name)) + name
    other_ext = struct.pack("!HH", 0x000a, 4) + b"\x00\x02\x00\x1d"
    exts = other_ext + sni_ext
    body = b"\x03\x03" + b"\x11" * 32 + b"\x00" + struct.pack("!H", 2) + b"\x13\x01" + b"\x01\x00" + struct.pack("!H", len(exts)) + exts
    hs = b"\x01" + struct.pack("!I", len(body))[1:] + body
    return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs


def write_pcap(path, frames, link=1, endian="<", ns=False):
    magic = 0xA1B23C4D if ns else 0xA1B2C3D4
    out = struct.pack(endian + "IHHiIII", magic, 2, 4, 0, 0, 65535, link)
    for i, f in enumerate(frames):
        out += struct.pack(endian + "IIII", 1_700_000_000 + i, 500 if not ns else 500_000, len(f), len(f)) + f
    Path(path).write_bytes(out)


def write_pcapng(path, frames, link=1, tsresol=None):
    def block(btype, body):
        body += b"\x00" * ((4 - len(body) % 4) % 4)
        n = 12 + len(body)
        return struct.pack("<II", btype, n) + body + struct.pack("<I", n)
    out = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1))
    opts = b""
    if tsresol is not None:
        opts = struct.pack("<HH", 9, 1) + bytes([tsresol]) + b"\x00\x00\x00" + struct.pack("<HH", 0, 0)
    out += block(1, struct.pack("<HHI", link, 0, 65535) + opts)
    div = 10 ** (tsresol if tsresol is not None else 6)
    for i, f in enumerate(frames):
        ts = int((1_700_000_000 + i) * div)
        out += block(6, struct.pack("<IIIII", 0, ts >> 32, ts & 0xFFFFFFFF, len(f), len(f)) + f)
    Path(path).write_bytes(out)


PC, ROUTER, DNS, WEB = "192.168.1.20", "192.168.1.1", "1.1.1.1", "93.184.216.34"


def sample_frames():
    return [
        eth(ipv4(PC, DNS, 17, udp(50000, 53, dns_query("example.com")))),
        eth(ipv4(DNS, PC, 17, udp(53, 50000, dns_answer("example.com", WEB)))),
        eth(ipv4(PC, DNS, 17, udp(50001, 53, dns_query("nope.invalid", qid=2)))),
        eth(ipv4(DNS, PC, 17, udp(53, 50001, dns_answer("nope.invalid", rcode=3, qid=2)))),
        eth(ipv4(PC, WEB, 6, tcp(50100, 443, flags=0x02, seq=1))),                         # SYN
        eth(ipv4(PC, WEB, 6, tcp(50100, 443, client_hello("example.com"), seq=2))),
        eth(ipv4(PC, WEB, 6, tcp(50100, 443, client_hello("example.com"), seq=2))),       # retransmission
        eth(ipv4(PC, WEB, 6, tcp(50200, 80, b"GET /login?token=SECRET123 HTTP/1.1\r\nHost: plain.example\r\n\r\n", seq=9))),
        eth(ipv4(WEB, PC, 6, tcp(80, 50200, b"HTTP/1.1 200 OK\r\n\r\n", seq=5))),
        eth(ipv4(WEB, PC, 6, tcp(443, 50300, flags=0x14, seq=7))),                        # RST
        eth(ipv4("0.0.0.0", "255.255.255.255", 17, udp(68, 67, dhcp(1, hostname="MYPC")))),
        eth(ipv4(ROUTER, "255.255.255.255", 17, udp(67, 68, dhcp(2, server=ROUTER, yours=PC)))),
        eth(struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 1, b"\x02" * 6, socket.inet_aton(PC), b"\x00" * 6,
                        socket.inet_aton(ROUTER)), etype=0x0806),
        eth(ipv4(PC, ROUTER, 1, b"\x08\x00\x00\x00\x00\x01\x00\x01")),                    # ping
        eth(ipv6("fe80::1", "ff02::fb", 17, udp(5353, 5353, dns_query("printer.local"))), etype=0x86DD),
        eth(ipv4(PC, "10.0.0.9", 17, udp(40000, 9999, b"x" * 1400)), vlan=20),
        eth(ipv4(PC, WEB, 6, b"\x00" * 8, frag=0x0010)),                                  # a later fragment
    ]


class Reading(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _summary(self, name, writer, **kw):
        f = self.dir / name
        writer(f, sample_frames(), **kw)
        return pcapread.summarize(f)

    def test_every_format_reads_the_same(self):
        base = self._summary("a.pcap", write_pcap)
        for name, writer, kw in (("b.pcap", write_pcap, {"endian": ">"}), ("c.pcap", write_pcap, {"ns": True}),
                                 ("d.pcapng", write_pcapng, {}), ("e.pcapng", write_pcapng, {"tsresol": 9})):
            s = self._summary(name, writer, **kw)
            self.assertEqual(s["packets"], base["packets"], name)
            self.assertEqual(s["protocols"], base["protocols"], name)
            self.assertEqual(s["dns_queries"], base["dns_queries"], name)
        self.assertEqual(base["packets"], 17)

    def test_pcapng_timestamp_resolution(self):
        f = self.dir / "t.pcapng"
        write_pcapng(f, sample_frames()[:3], tsresol=9)
        pk = list(pcapread.packets(f))
        self.assertAlmostEqual(pk[0]["frame.time_epoch"], 1_700_000_000, places=3)
        self.assertAlmostEqual(pk[2]["frame.time_epoch"] - pk[0]["frame.time_epoch"], 2.0, places=3)

    def test_what_the_summary_finds(self):
        s = self._summary("a.pcap", write_pcap)
        self.assertIn(("example.com", 1), s["dns_queries"])
        self.assertEqual(s["dns_failures"], [{"name": "nope.invalid", "result": "no such name", "count": 1}])
        self.assertEqual(s["dns_servers"][0][0], DNS)
        self.assertEqual(s["tls_servers"], [("example.com", 2)])
        self.assertEqual(s["http_plain"], [("plain.example", 1)])
        self.assertEqual(s["tcp_retransmissions"], 1)
        self.assertEqual(s["tcp_resets"], 1)
        types = [d["type"] for d in s["dhcp"]]
        self.assertEqual(types, ["DISCOVER", "OFFER"])
        self.assertEqual(s["dhcp"][1]["server"], ROUTER)
        self.assertEqual(s["dhcp"][1]["address"], PC)
        for proto in ("arp", "icmp", "ipv6", "vlan", "dns", "dhcp", "tls", "http", "tcp", "udp"):
            self.assertIn(proto, s["protocols"], proto)
        self.assertEqual(s["malformed"], 0)

    def test_query_strings_never_kept(self):
        f = self.dir / "a.pcap"
        write_pcap(f, sample_frames())
        pk = pcapread.load(f)
        uris = [p["http.request.uri"] for p in pk if "http.request.uri" in p]
        self.assertEqual(uris, ["/login"])
        text = pcapread.report(str(f))
        self.assertNotIn("SECRET123", text)
        self.assertIn("Unencrypted HTTP requests to: plain.example", text)
        self.assertIn("encrypted content isn't read", text)

    def test_loopback_and_raw_ip_links(self):
        inner = ipv4("127.0.0.1", "127.0.0.1", 17, udp(5000, 53, dns_query("localhost.test")))
        f = self.dir / "lo.pcap"
        write_pcap(f, [struct.pack("<I", 2) + inner], link=0)
        self.assertEqual(pcapread.summarize(f)["dns_queries"], [("localhost.test", 1)])
        g = self.dir / "raw.pcapng"
        write_pcapng(g, [inner], link=101)
        self.assertEqual(pcapread.summarize(g)["dns_queries"], [("localhost.test", 1)])

    def test_damaged_and_wrong_files(self):
        f = self.dir / "a.pcap"
        write_pcap(f, sample_frames())
        data = f.read_bytes()
        (self.dir / "cut.pcap").write_bytes(data[:-30])           # cut mid-packet: keep the whole ones
        self.assertEqual(pcapread.summarize(self.dir / "cut.pcap")["packets"], 16)
        (self.dir / "x.pcap").write_bytes(b"PK\x03\x04" + b"\x00" * 40)
        self.assertIn("not a .pcap or .pcapng", pcapread.report(str(self.dir / "x.pcap")))
        self.assertIn("no capture file", pcapread.report(str(self.dir / "missing.pcap")))
        # garbage inside a packet doesn't crash the reader
        bad = eth(ipv4(PC, DNS, 17, udp(1, 53, b"\x00\x01\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\xc0\xff")))
        write_pcap(self.dir / "bad.pcap", [bad, eth(b"\x45")])
        s = pcapread.summarize(self.dir / "bad.pcap")
        self.assertEqual(s["packets"], 2)

    def test_pktmon_style_copies_are_not_retransmissions(self):
        hello = eth(ipv4(PC, WEB, 6, tcp(50100, 443, client_hello("example.com"), seq=2)))
        f = self.dir / "dup.pcapng"
        write_pcapng(f, [hello, hello, hello], tsresol=9)            # same bytes 1 s apart: a real retransmission
        self.assertEqual(pcapread.summarize(f)["tcp_retransmissions"], 2)
        g = self.dir / "copies.pcap"
        out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        for usec in (100, 101, 102):                                # same bytes within microseconds: copies of one packet
            out += struct.pack("<IIII", 1_700_000_000, usec, len(hello), len(hello)) + hello
        g.write_bytes(out)
        s = pcapread.summarize(g)
        self.assertEqual((s["packets"], s["tcp_retransmissions"], s["duplicates"]), (1, 0, 2))
        self.assertIn("Left out 2 duplicate copies", pcapread.describe(s))

    def test_dns_pointer_loop_is_bounded(self):
        loop = struct.pack("!HHHHHH", 1, 0x0100, 1, 0, 0, 0) + b"\xc0\x0c"
        write_pcap(self.dir / "loop.pcap", [eth(ipv4(PC, DNS, 17, udp(1, 53, loop)))])
        s = pcapread.summarize(self.dir / "loop.pcap")
        self.assertEqual(s["packets"], 1)
        self.assertEqual(s["dns_queries"], [])

    def test_filter_applied_to_capture(self):
        f = self.dir / "a.pcap"
        write_pcap(f, sample_frames())
        s = pcapread.summarize(f, "dns.flags.response == 1 && dns.flags.rcode != 0")
        self.assertEqual(s["packets"], 1)
        self.assertEqual(s["packets_in_file"], 17)
        self.assertEqual(pcapread.summarize(f, "ip.addr == 93.184.216.0/24")["packets"], 7)
        self.assertEqual(pcapread.summarize(f, "tcp.port in {80 443}")["packets"], 6)
        self.assertEqual(pcapread.summarize(f, "tcp.analysis.retransmission")["packets"], 1)
        self.assertEqual(pcapread.summarize(f, 'tls.handshake.extensions_server_name contains "EXAMPLE"')["packets"], 2)
        self.assertEqual(pcapread.summarize(f, "vlan.id == 20")["packets"], 1)
        self.assertEqual(pcapread.summarize(f, "!(arp || dhcp || icmp)")["packets"], 13)
        s = pcapread.summarize(f, "tcp.analysis.zero_window")
        self.assertEqual(s["unsupported_fields"], ["tcp.analysis.zero_window"])
        self.assertIn("I don't decode tcp.analysis.zero_window", pcapread.describe(s))
        with self.assertRaises(pcapread.CaptureError):
            pcapread.summarize(f, "ip.addr = 1.2.3.4")


class Filters(unittest.TestCase):
    def test_classic_mistakes_explained(self):
        c = wsfilter.check("tcp.port == 80 or 443")
        self.assertFalse(c["ok"])
        self.assertIn("needs its field again", c["error"])
        self.assertIn("use '==' to compare", wsfilter.check("ip.addr = 10.0.0.1")["error"])
        c = wsfilter.check("host 10.0.0.1 and not port 22")
        self.assertIn("capture-filter (BPF) syntax", c["error"])
        self.assertIn("ip.addr == 10.0.0.1 && !((tcp.port == 22 || udp.port == 22))", c["hint"])
        self.assertTrue(wsfilter.check(c["hint"].split(": ", 1)[1])["ok"])     # the suggested fix is itself valid
        self.assertIn("takes a number", wsfilter.check("tcp.port == https")["error"])
        self.assertIn("never closed", wsfilter.check("(dns || arp")["error"])
        self.assertIn("MAC address", wsfilter.check("eth.addr == 12:34")["error"])
        self.assertIn("isn't valid", wsfilter.check('dns.qry.name matches "(("')["error"])
        self.assertFalse(wsfilter.check("")["ok"])

    def test_valid_filters_pass(self):
        for e in ("dns", "ip.src == 192.168.1.0/24 && !tcp.port == 22", "tcp.port in {80 443 8000..8080}",
                  'http.host contains "example" || tls.handshake.extensions_server_name matches "^api\\\\."',
                  "frame.len > 1000 xor udp", "eth.addr == AA-BB-CC-DD-EE-FF", "tcp.flags.syn eq 1 and tcp.flags.ack eq 0",
                  "ipv6.addr == fe80::/10", "not arp"):
            c = wsfilter.check(e)
            self.assertTrue(c["ok"], (e, c["error"]))
            self.assertEqual(c["unknown_fields"], [], e)

    def test_unknown_fields_flagged_not_rejected(self):
        c = wsfilter.check("gquic.tag == 3")
        self.assertTrue(c["ok"])
        self.assertEqual(c["unknown_fields"], ["gquic.tag"])
        self.assertIn("check the spelling", wsfilter.verify("gquic.tag == 3"))

    def test_plain_words(self):
        cases = {
            "dns failures": "dns.flags.response == 1 && dns.flags.rcode != 0",
            "traffic to 10.0.0.5 but not port 22": "ip.dst == 10.0.0.5 && !(tcp.port == 22 || udp.port == 22)",
            "from fe80::1": "ipv6.src == fe80::1",
            "dns or dhcp": "(dns || dhcp)",
            "resets": "tcp.flags.reset == 1",
            "packets bigger than 1400": "frame.len > 1400",
            "tcp port 3389": "tcp.port == 3389",
        }
        for text, want in cases.items():
            r = wsfilter.build(text)
            self.assertTrue(r["ok"], text)
            self.assertEqual(r["filter"], want, text)
            self.assertTrue(wsfilter.check(r["filter"])["ok"], text)
        r = wsfilter.build("the cat videos")
        self.assertFalse(r["ok"])
        self.assertEqual(r["unknown"], ["the cat videos"])
        self.assertIn("couldn't turn 'the cat videos'", wsfilter.make("the cat videos"))
        r = wsfilter.build("dns and penguins")                     # one unknown part: no half-built guess
        self.assertFalse(r["ok"])
        self.assertEqual(r["unknown"], ["penguins"])

    def test_library(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        lib = d / "filters.json"
        self.assertIn("Not saved", wsfilter.save("bad", "ip.addr = 1", lib))
        self.assertIn("Saved 'RDP'", wsfilter.save("RDP", "tcp.port == 3389", lib))
        self.assertIn("RDP: tcp.port == 3389", wsfilter.library(lib))
        self.assertIn("DNS failures", wsfilter.library(lib))               # built-ins listed too
        self.assertEqual(wsfilter.get("rdp", lib), "tcp.port == 3389")
        self.assertEqual(wsfilter.resolve("RDP", lib), "tcp.port == 3389")
        self.assertEqual(wsfilter.resolve("dns failures", lib), wsfilter.STARTERS["DNS failures"])
        self.assertEqual(wsfilter.resolve("traffic to 10.0.0.5", lib), "ip.dst == 10.0.0.5")
        self.assertIn("Deleted", wsfilter.delete("RDP", lib))
        self.assertIn("No saved filter", wsfilter.delete("RDP", lib))
        self.assertIsNone(wsfilter.get("RDP", lib))
        for name, f in wsfilter.STARTERS.items():
            self.assertTrue(wsfilter.check(f)["ok"], name)


class Tshark(unittest.TestCase):
    D = "1. \\Device\\NPF_{AAA} (Wi-Fi)\n2. \\Device\\NPF_{BBB} (Ethernet 2)\n3. \\Device\\NPF_Loopback (Adapter for loopback traffic capture)\n"

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.calls = []

    def fake(self, write=True):
        def run(args, timeout):
            self.calls.append((args, timeout))
            if args[1] == "-D":
                return 0, self.D, ""
            if write:
                write_pcap(args[args.index("-w") + 1], sample_frames())
            return 0, "", ""
        return run

    def test_interfaces_and_picking(self):
        items = tshark.interfaces("tshark.exe", self.fake())
        self.assertEqual([i["name"] for i in items], ["Wi-Fi", "Ethernet 2", "Adapter for loopback traffic capture"])
        self.assertEqual(tshark.pick(items, "2")["device"], "\\Device\\NPF_{BBB}")
        self.assertEqual(tshark.pick(items, "wi-fi")["number"], 1)
        self.assertEqual(tshark.pick(items, "")["number"], 1)          # the obvious real adapter
        self.assertIsNone(tshark.pick(items, "e"))                     # ambiguous: no guess
        self.assertIsNone(tshark.pick([items[2]], ""))                 # only loopback: ask

    def test_capture_bounded_and_summarised(self):
        with unittest.mock.patch.object(tshark, "find", return_value="C:\\Program Files\\Wireshark\\tshark.exe"):
            out = tshark.capture("wi-fi", seconds=9999, packets=10**9, capture_filter="port 53", folder=self.dir, run=self.fake())
        args, timeout = self.calls[-1]
        self.assertIn("duration:300", args)
        self.assertEqual(args[args.index("-c") + 1], "100000")
        self.assertEqual(args[args.index("-f") + 1], "port 53")       # one argument, no shell
        self.assertEqual(args[args.index("-i") + 1], "\\Device\\NPF_{AAA}")
        self.assertEqual(timeout, 330)
        self.assertIn("Captured 300 s on Wi-Fi", out)
        self.assertIn("example.com", out)
        self.assertEqual(len(list(self.dir.glob("capture-*.pcapng"))), 1)

    def test_refusals(self):
        with unittest.mock.patch.object(tshark, "find", return_value="tshark.exe"):
            self.assertIn("characters I won't pass on", tshark.capture("1", capture_filter="port 53; calc", folder=self.dir,
                                                                       run=self.fake()))
            self.assertIn("Which adapter?", tshark.capture("e", folder=self.dir, run=self.fake()))
            self.assertIn("Emergency Stop", tshark.capture("1", folder=self.dir, run=self.fake(), should_stop=lambda: True))
            self.assertIn("didn't produce a file", tshark.capture("1", folder=self.dir, run=self.fake(write=False)))
        self.assertEqual([c for c in self.calls if "-w" in c[0]][:1] and len([c for c in self.calls if "-w" in c[0]]), 1)
        with unittest.mock.patch.object(tshark, "find", return_value=""):
            self.assertIn("isn't installed", tshark.capture("1", folder=self.dir))
            self.assertIn("isn't installed", tshark.status())



class AlwaysNo(Approver):
    def __init__(self):
        self.requests = []

    def request(self, req):
        self.requests.append(req)
        return False


class Registry(PMCase):
    def test_capture_always_asks_and_no_means_no(self):
        app = self.make_app()
        started = []
        with unittest.mock.patch.object(tshark, "capture", side_effect=lambda *a, **k: started.append(a) or "captured"):
            no = AlwaysNo()
            r = app.registry.call("capture.start", {"interface": "wi-fi", "seconds": "20"}, CallContext(approver=no))
            self.assertFalse(r.ok)
            self.assertEqual(started, [])
            self.assertEqual(len(no.requests), 1)
            self.assertIn("captures network traffic for 20 s on wi-fi", no.requests[0].reason + no.requests[0].summary)
            yes = AlwaysYes()
            r = app.registry.call("capture.start", {"interface": "wi-fi", "seconds": "20"}, CallContext(approver=yes))
            self.assertTrue(r.ok, r.output)
            self.assertEqual(len(started), 1)
        for tool in ("capture.summary", "wireshark.filter", "wireshark.check", "wireshark.filters", "capture.status"):
            risk = app.registry.get(tool).risk
            self.assertLess(risk if isinstance(risk, int) else risk({})[0], 3, tool)     # reading and filter help never ask


class Routing(unittest.TestCase):
    def test_phrases(self):
        from pacman_ai.core import offline
        cases = {
            "summarize the capture C:\\Users\\Me\\Desktop\\slow.pcapng with filter dns failures":
                ("capture.summary", {"path": "C:\\Users\\Me\\Desktop\\slow.pcapng", "filter": "dns failures"}),
            "make a wireshark filter for traffic to 10.0.0.5": ("wireshark.filter", {"text": "traffic to 10.0.0.5"}),
            "is this wireshark filter right: tcp.port == 80 or 443": ("wireshark.check", {"filter": "tcp.port == 80 or 443"}),
            "save filter tcp.port == 3389 as RDP": ("wireshark.save", {"filter": "tcp.port == 3389", "name": "RDP"}),
            "capture network traffic for 2 minutes on wi-fi": ("capture.start", {"interface": "wi-fi", "seconds": 120}),
            "is wireshark installed": ("capture.status", {}),
        }
        for text, (tool, args) in cases.items():
            r = offline.intent(text)
            self.assertEqual((r["tool"], r["args"]), (tool, args), text)


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(os.name == "nt" and shutil.which("pktmon") and _is_admin(), "needs Windows pktmon and admin (CI runner)")
class RealWindowsCapture(unittest.TestCase):
    """Capture real traffic with Windows' built-in pktmon, convert with etl2pcap, read it with pcapread."""

    def test_pktmon_capture_reads(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        etl, out = d / "t.etl", d / "t.pcapng"
        run = lambda *a: subprocess.run(["pktmon", *a], capture_output=True, text=True, timeout=60)  # noqa: E731
        run("stop")
        start = run("start", "--capture", "--pkt-size", "0", "--file-name", str(etl))
        if start.returncode != 0:
            self.skipTest("pktmon start failed: " + (start.stdout + start.stderr).strip()[:200])
        try:
            subprocess.run(["nslookup", "example.com", "8.8.8.8"], capture_output=True, timeout=20)
            try:
                urllib.request.urlopen("https://example.com/", timeout=15).read(100)
            except OSError:
                pass
        finally:
            run("stop")
        conv = run("etl2pcap", str(etl), "--out", str(out))
        self.assertEqual(conv.returncode, 0, conv.stdout + conv.stderr)
        s = pcapread.summarize(out)
        print(f"\nREAL CAPTURE: {s['packets']} packets, protocols {dict(list(s['protocols'].items())[:8])}, "
              f"dns {s['dns_queries'][:3]}, tls {s['tls_servers'][:3]}, duplicate copies dropped {s['duplicates']}, "
              f"retransmissions {s['tcp_retransmissions']}")
        self.assertGreater(s["packets"], 0)
        self.assertTrue({"ip", "ipv6"} & set(s["protocols"]))
        names = {n for n, _ in s["dns_queries"]} | {n for n, _ in s["tls_servers"]}
        self.assertTrue(any("example.com" in n for n in names), names)
        self.assertEqual(pcapread.summarize(out, 'dns.qry.name contains "example.com" || '
                                                 'tls.handshake.extensions_server_name contains "example.com"')["packets"] > 0, True)


import unittest.mock  # noqa: E402

if __name__ == "__main__":
    unittest.main()

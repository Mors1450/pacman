"""Read packet-capture files and summarise them (blueprint 415), standard library only.

Reads classic .pcap (micro/nanosecond, either byte order) and .pcapng (section, interface, enhanced/simple packet blocks)
written by Wireshark, tshark, Npcap or Windows `pktmon etl2pcap`. Link types: Ethernet (with VLAN tags), BSD loopback (Npcap's
loopback adapter) and raw IPv4/IPv6.

Each packet becomes a dict keyed by Wireshark display-filter field names (ip.src, tcp.port, dns.qry.name, ...), so the same
filters a person types into Wireshark can be checked and applied here (winapp/wsfilter.py). Only headers and a few
plain-text fields are decoded: DNS questions/answers, DHCP message types, the TLS ClientHello server name and the HTTP request
line + Host. Encrypted content is never read, and URL query strings are dropped (they often hold tokens).
"""
from __future__ import annotations

import ipaddress
import struct
from collections import Counter, defaultdict
from pathlib import Path

MAX_PACKETS = 500_000
DNS_TYPES = {1: "A", 2: "NS", 5: "CNAME", 6: "SOA", 12: "PTR", 15: "MX", 16: "TXT", 28: "AAAA", 33: "SRV", 65: "HTTPS", 255: "ANY"}
DNS_RCODES = {0: "ok", 1: "format error", 2: "server failure", 3: "no such name", 5: "refused"}
DHCP_TYPES = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE", 5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}
HTTP_METHODS = (b"GET ", b"POST ", b"PUT ", b"HEAD ", b"DELETE ", b"PATCH ", b"OPTIONS ", b"CONNECT ")


class CaptureError(ValueError):
    pass


# ------------------------------------------------------------------ file formats
def _frames(data: bytes):
    """Yield (timestamp, original length, link type, frame bytes)."""
    if len(data) < 24:
        raise CaptureError("this file is too short to be a packet capture")
    head = data[:4]
    if head == b"\x0a\x0d\x0d\x0a":
        yield from _pcapng(data)
        return
    for endian, ns in (("<", False), (">", False), ("<", True), (">", True)):
        magic = 0xA1B23C4D if ns else 0xA1B2C3D4
        if struct.unpack(endian + "I", head)[0] == magic:
            break
    else:
        raise CaptureError("not a .pcap or .pcapng file (Wireshark can convert other formats: File > Save As > pcapng)")
    link = struct.unpack(endian + "I", data[20:24])[0] & 0xFFFF
    div = 1e9 if ns else 1e6
    pos = 24
    while pos + 16 <= len(data):
        sec, frac, incl, orig = struct.unpack(endian + "IIII", data[pos:pos + 16])
        pos += 16
        if incl > 262144 or pos + incl > len(data):
            break                                      # truncated or damaged: keep what we read
        yield sec + frac / div, orig, link, data[pos:pos + incl]
        pos += incl


def _pcapng(data: bytes):
    pos, endian, ifaces = 0, "<", []
    while pos + 12 <= len(data):
        btype = struct.unpack(endian + "I", data[pos:pos + 4])[0]
        if btype == 0x0A0D0D0A:                        # section header: byte order can change per section
            bom = data[pos + 8:pos + 12]
            endian = "<" if bom == b"\x4d\x3c\x2b\x1a" else ">" if bom == b"\x1a\x2b\x3c\x4d" else None
            if endian is None:
                raise CaptureError("damaged pcapng section header")
            ifaces = []
        blen = struct.unpack(endian + "I", data[pos + 4:pos + 8])[0]
        if blen < 12 or pos + blen > len(data):
            break
        body = data[pos + 8:pos + blen - 4]
        if btype == 1 and len(body) >= 8:              # interface description
            link = struct.unpack(endian + "H", body[:2])[0]
            ifaces.append([link, _tsresol(body[8:], endian)])
        elif btype == 6 and len(body) >= 20:           # enhanced packet
            iid, hi, lo, cap, orig = struct.unpack(endian + "IIIII", body[:20])
            if iid < len(ifaces):
                link, div = ifaces[iid]
                yield ((hi << 32) | lo) / div, orig, link, body[20:20 + cap]
        elif btype == 3 and len(body) >= 4 and ifaces:  # simple packet: no timestamp
            orig = struct.unpack(endian + "I", body[:4])[0]
            yield 0.0, orig, ifaces[0][0], body[4:4 + min(orig, len(body) - 4)]
        elif btype == 2 and len(body) >= 20:           # obsolete packet block
            iid, _drops, hi, lo, cap, orig = struct.unpack(endian + "HHIIII", body[:20])
            if iid < len(ifaces):
                link, div = ifaces[iid]
                yield ((hi << 32) | lo) / div, orig, link, body[20:20 + cap]
        pos += blen


def _tsresol(opts: bytes, endian: str) -> float:
    pos = 0
    while pos + 4 <= len(opts):
        code, length = struct.unpack(endian + "HH", opts[pos:pos + 4])
        if code == 0:
            break
        if code == 9 and length >= 1:
            v = opts[pos + 4]
            return float(2 ** (v & 0x7F)) if v & 0x80 else float(10 ** v)
        pos += 4 + ((length + 3) & ~3)
    return 1e6


# ------------------------------------------------------------------ protocol decoding
def _mac(b: bytes) -> str:
    return ":".join(f"{x:02x}" for x in b)


def decode(ts: float, orig: int, link: int, frame: bytes) -> dict:
    p: dict = {"frame.time_epoch": ts, "frame.len": orig, "frame.cap_len": len(frame), "_protos": ["frame"]}
    try:
        if link == 1:                                  # Ethernet
            if len(frame) < 14:
                return p
            p["eth.dst"], p["eth.src"] = _mac(frame[0:6]), _mac(frame[6:12])
            p["eth.addr"] = [p["eth.src"], p["eth.dst"]]
            p["_protos"].append("eth")
            etype, off = struct.unpack("!H", frame[12:14])[0], 14
            while etype in (0x8100, 0x88A8) and len(frame) >= off + 4:
                p["vlan.id"] = struct.unpack("!H", frame[off:off + 2])[0] & 0x0FFF
                p["_protos"].append("vlan")
                etype, off = struct.unpack("!H", frame[off + 2:off + 4])[0], off + 4
            p["eth.type"] = etype
            if etype == 0x0800:
                _ipv4(p, frame[off:])
            elif etype == 0x86DD:
                _ipv6(p, frame[off:])
            elif etype == 0x0806:
                _arp(p, frame[off:])
        elif link in (0, 108):                         # BSD loopback (Npcap loopback adapter)
            fam = struct.unpack("<I" if link == 0 else "!I", frame[:4])[0] if len(frame) >= 4 else -1
            if fam == 2:
                _ipv4(p, frame[4:])
            elif fam in (23, 24, 28, 30):
                _ipv6(p, frame[4:])
        elif link in (101, 228, 229, 12, 14):           # raw IP
            v = frame[0] >> 4 if frame else 0
            if v == 4:
                _ipv4(p, frame)
            elif v == 6:
                _ipv6(p, frame)
    except (struct.error, IndexError, ValueError):
        p["_malformed"] = True
    return p


def _arp(p: dict, b: bytes) -> None:
    p["_protos"].append("arp")
    if len(b) >= 28:
        p["arp.opcode"] = struct.unpack("!H", b[6:8])[0]
        p["arp.src.proto_ipv4"] = str(ipaddress.IPv4Address(b[14:18]))
        p["arp.dst.proto_ipv4"] = str(ipaddress.IPv4Address(b[24:28]))


def _ipv4(p: dict, b: bytes) -> None:
    if len(b) < 20:
        return
    ihl = (b[0] & 0x0F) * 4
    total = struct.unpack("!H", b[2:4])[0]
    frag = struct.unpack("!H", b[6:8])[0]
    p["_protos"].append("ip")
    p["ip.ttl"], p["ip.proto"] = b[8], b[9]
    p["ip.src"], p["ip.dst"] = str(ipaddress.IPv4Address(b[12:16])), str(ipaddress.IPv4Address(b[16:20]))
    p["ip.addr"] = [p["ip.src"], p["ip.dst"]]
    p["_src"], p["_dst"] = p["ip.src"], p["ip.dst"]
    if frag & 0x1FFF:                                  # later fragment: no transport header in it
        return
    end = total if ihl <= total <= len(b) else len(b)
    _l4(p, b[9], b[ihl:end])


def _ipv6(p: dict, b: bytes) -> None:
    if len(b) < 40:
        return
    p["_protos"].append("ipv6")
    nh, plen = b[6], struct.unpack("!H", b[4:6])[0]
    p["ipv6.hlim"] = b[7]
    p["ipv6.src"], p["ipv6.dst"] = str(ipaddress.IPv6Address(b[8:24])), str(ipaddress.IPv6Address(b[24:40]))
    p["ipv6.addr"] = [p["ipv6.src"], p["ipv6.dst"]]
    p["_src"], p["_dst"] = p["ipv6.src"], p["ipv6.dst"]
    rest = b[40:40 + plen] if plen else b[40:]
    for _ in range(8):                                 # extension headers
        if nh in (0, 43, 60) and len(rest) >= 8:
            nh, rest = rest[0], rest[(rest[1] + 1) * 8:]
        elif nh == 44 and len(rest) >= 8:
            if struct.unpack("!H", rest[2:4])[0] & 0xFFF8:
                return
            nh, rest = rest[0], rest[8:]
        else:
            break
    _l4(p, nh, rest)


def _l4(p: dict, proto: int, b: bytes) -> None:
    if proto == 6 and len(b) >= 20:
        sport, dport, seq, ack, offf = struct.unpack("!HHIIH", b[:14])
        off, flags = (offf >> 12) * 4, offf & 0x01FF
        p["_protos"].append("tcp")
        p.update({"tcp.srcport": sport, "tcp.dstport": dport, "tcp.port": [sport, dport], "tcp.seq_raw": seq, "tcp.ack_raw": ack,
                  "tcp.flags.syn": int(bool(flags & 0x02)), "tcp.flags.ack": int(bool(flags & 0x10)),
                  "tcp.flags.reset": int(bool(flags & 0x04)), "tcp.flags.fin": int(bool(flags & 0x01)),
                  "tcp.flags.push": int(bool(flags & 0x08))})
        payload = b[off:] if 20 <= off <= len(b) else b""
        p["tcp.len"] = len(payload)
        if payload:
            if (sport == 53 or dport == 53) and len(payload) > 2:
                _dns(p, payload[2:])
            elif payload[:1] == b"\x16" and len(payload) > 9 and payload[5] == 1:
                _tls_hello(p, payload)
            elif payload.startswith(HTTP_METHODS):
                _http(p, payload)
            elif payload.startswith(b"HTTP/1."):
                p["_protos"].append("http")
                p["http.response"] = 1
                parts = payload.split(b"\r\n", 1)[0].split(b" ")
                if len(parts) > 1 and parts[1].isdigit():
                    p["http.response.code"] = int(parts[1])
    elif proto == 17 and len(b) >= 8:
        sport, dport = struct.unpack("!HH", b[:4])
        p["_protos"].append("udp")
        p.update({"udp.srcport": sport, "udp.dstport": dport, "udp.port": [sport, dport], "udp.length": len(b)})
        payload = b[8:]
        if 53 in (sport, dport) or 5353 in (sport, dport):
            _dns(p, payload)
        elif {sport, dport} & {67, 68}:
            _dhcp(p, payload)
        elif 443 in (sport, dport) and payload[:1] and payload[0] & 0x80:
            p["_protos"].append("quic")
    elif proto == 1 and len(b) >= 2:
        p["_protos"].append("icmp")
        p["icmp.type"], p["icmp.code"] = b[0], b[1]
    elif proto == 58 and len(b) >= 2:
        p["_protos"].append("icmpv6")
        p["icmpv6.type"], p["icmpv6.code"] = b[0], b[1]


def _name(b: bytes, pos: int) -> tuple[str, int]:
    labels, jumped, end, hops = [], False, pos, 0
    while pos < len(b) and hops < 64:
        n = b[pos]
        if n == 0:
            pos += 1
            break
        if n & 0xC0 == 0xC0:
            if pos + 1 >= len(b):
                raise ValueError("bad pointer")
            if not jumped:
                end = pos + 2
            pos, jumped, hops = ((n & 0x3F) << 8) | b[pos + 1], True, hops + 1
            continue
        labels.append(b[pos + 1:pos + 1 + n].decode("ascii", "replace"))
        pos += 1 + n
    else:
        raise ValueError("bad name")
    return ".".join(labels), (end if jumped else pos)


def _dns(p: dict, b: bytes) -> None:
    if len(b) < 12:
        return
    _id, flags, qd, an = struct.unpack("!HHHH", b[:8])
    p["_protos"].append("dns")
    p["dns.flags.response"] = int(bool(flags & 0x8000))
    p["dns.flags.rcode"] = flags & 0x000F
    p["dns.count.answers"] = an
    pos = 12
    try:
        if qd:
            name, pos = _name(b, pos)
            qtype = struct.unpack("!H", b[pos:pos + 2])[0]
            pos += 4
            p["dns.qry.name"], p["dns.qry.type"] = name, qtype
            for _ in range(qd - 1):
                _, pos = _name(b, pos)
                pos += 4
        answers_a, answers_aaaa = [], []
        for _ in range(min(an, 32)):
            _, pos = _name(b, pos)
            rtype, _cls, _ttl, rlen = struct.unpack("!HHIH", b[pos:pos + 10])
            pos += 10
            rdata = b[pos:pos + rlen]
            if rtype == 1 and rlen == 4:
                answers_a.append(str(ipaddress.IPv4Address(rdata)))
            elif rtype == 28 and rlen == 16:
                answers_aaaa.append(str(ipaddress.IPv6Address(rdata)))
            pos += rlen
        if answers_a:
            p["dns.a"] = answers_a
        if answers_aaaa:
            p["dns.aaaa"] = answers_aaaa
    except (ValueError, struct.error):
        p["_dns_partial"] = True


def _dhcp(p: dict, b: bytes) -> None:
    if len(b) < 240 or b[236:240] != b"\x63\x82\x53\x63":
        return
    p["_protos"].append("dhcp")
    p["dhcp.ip.your"] = str(ipaddress.IPv4Address(b[16:20]))
    pos = 240
    while pos < len(b):
        code = b[pos]
        if code == 255:
            break
        if code == 0:
            pos += 1
            continue
        if pos + 1 >= len(b):
            break
        n = b[pos + 1]
        val = b[pos + 2:pos + 2 + n]
        if code == 53 and n == 1:
            p["dhcp.option.dhcp"] = val[0]
        elif code == 54 and n == 4:
            p["dhcp.option.dhcp_server_id"] = str(ipaddress.IPv4Address(val))
        elif code == 12:
            p["dhcp.option.hostname"] = val.decode("ascii", "replace")
        pos += 2 + n


def _tls_hello(p: dict, b: bytes) -> None:
    p["_protos"].append("tls")
    p["tls.handshake.type"] = 1
    try:
        pos = 5 + 4 + 2 + 32                           # record header, handshake header, version, random
        pos += 1 + b[pos]                              # session id
        pos += 2 + struct.unpack("!H", b[pos:pos + 2])[0]  # cipher suites
        pos += 1 + b[pos]                              # compression methods
        end = pos + 2 + struct.unpack("!H", b[pos:pos + 2])[0]
        pos += 2
        while pos + 4 <= min(end, len(b)):
            etype, elen = struct.unpack("!HH", b[pos:pos + 4])
            if etype == 0 and elen >= 5:
                nlen = struct.unpack("!H", b[pos + 7:pos + 9])[0]
                p["tls.handshake.extensions_server_name"] = b[pos + 9:pos + 9 + nlen].decode("ascii", "replace")
                return
            pos += 4 + elen
    except (IndexError, struct.error):
        return


def _http(p: dict, b: bytes) -> None:
    p["_protos"].append("http")
    head = b.split(b"\r\n\r\n", 1)[0].split(b"\r\n")
    parts = head[0].split(b" ")
    p["http.request"] = 1
    p["http.request.method"] = parts[0].decode("ascii", "replace")
    if len(parts) > 1:
        p["http.request.uri"] = parts[1].split(b"?", 1)[0].decode("ascii", "replace")[:200]  # drop query strings
    for line in head[1:]:
        if line.lower().startswith(b"host:"):
            p["http.host"] = line[5:].strip().decode("ascii", "replace")[:200]


# ------------------------------------------------------------------ reading and summarising
DUP_WINDOW = 0.005          # seconds: the same bytes again this soon is a second copy of one packet, not a new one


def packets(path, limit: int = MAX_PACKETS, dedupe: bool = True, stats: dict | None = None):
    """Decoded packets. Windows' pktmon logs one packet at several points in the network stack; identical frames within
    DUP_WINDOW are dropped (and counted in stats['duplicates']) so they don't look like extra traffic or retransmissions."""
    import hashlib
    f = Path(path)
    if not f.is_file():
        raise CaptureError(f"no capture file at {f}")
    data = f.read_bytes()
    recent: dict = {}
    dups = 0
    for i, (ts, orig, link, frame) in enumerate(_frames(data)):
        if i >= limit:
            break
        if dedupe:
            key = hashlib.blake2b(frame, digest_size=12).digest()
            last = recent.get(key)
            if last is not None and ts - last <= DUP_WINDOW:
                dups += 1
                recent[key] = ts
                continue
            recent[key] = ts
            if len(recent) > 4096:
                cutoff = ts - DUP_WINDOW
                recent = {k: v for k, v in recent.items() if v >= cutoff}
        yield decode(ts, orig, link, frame)
    if stats is not None:
        stats["duplicates"] = dups


def _mark_retransmissions(pkts: list[dict]) -> None:
    seen: dict = defaultdict(set)
    for p in pkts:
        if "tcp" in p["_protos"] and p.get("tcp.len"):
            key = (p.get("_src"), p.get("tcp.srcport"), p.get("_dst"), p.get("tcp.dstport"))
            mark = (p["tcp.seq_raw"], p["tcp.len"])
            if mark in seen[key]:
                p["tcp.analysis.retransmission"] = 1
                p["_protos"].append("tcp.analysis.retransmission")
            elif len(seen[key]) < 20000:
                seen[key].add(mark)


def load(path, limit: int = MAX_PACKETS, stats: dict | None = None) -> list[dict]:
    pkts = list(packets(path, limit, stats=stats))
    _mark_retransmissions(pkts)
    return pkts


def summarize(path, display_filter: str = "", limit: int = MAX_PACKETS) -> dict:
    st: dict = {}
    pkts = load(path, limit, st)
    total = len(pkts)
    unsupported: list[str] = []
    if display_filter.strip():
        from pacman_ai.winapp import wsfilter
        check = wsfilter.check(display_filter)
        if not check["ok"]:
            raise CaptureError("filter problem: " + check["error"])
        unsupported = wsfilter.unsupported_fields(check["tree"])
        pkts = [p for p in pkts if wsfilter.evaluate(check["tree"], p)]
    protos = Counter(x for p in pkts for x in set(p["_protos"]) if x != "frame")
    conv: dict = defaultdict(lambda: [0, 0])
    for p in pkts:
        if "_src" in p:
            proto = "tcp" if "tcp" in p["_protos"] else "udp" if "udp" in p["_protos"] else "other"
            a = (p["_src"], p.get("tcp.srcport", p.get("udp.srcport")))
            b = (p["_dst"], p.get("tcp.dstport", p.get("udp.dstport")))
            key = (proto,) + tuple(sorted([a, b], key=str))
            conv[key][0] += 1
            conv[key][1] += p["frame.len"]
    queries = Counter(p["dns.qry.name"] for p in pkts if "dns.qry.name" in p and not p.get("dns.flags.response"))
    failures = Counter((p.get("dns.qry.name", "?"), DNS_RCODES.get(p["dns.flags.rcode"], f"code {p['dns.flags.rcode']}"))
                       for p in pkts if p.get("dns.flags.response") and p.get("dns.flags.rcode"))
    dns_servers = Counter(p["_dst"] for p in pkts if "dns.qry.name" in p and not p.get("dns.flags.response") and "_dst" in p)
    times = [p["frame.time_epoch"] for p in pkts if p["frame.time_epoch"]]
    return {
        "file": str(path), "packets": len(pkts), "packets_in_file": total, "filter": display_filter.strip(),
        "unsupported_fields": unsupported,
        "bytes": sum(p["frame.len"] for p in pkts),
        "seconds": round(max(times) - min(times), 3) if times else 0.0,
        "protocols": dict(protos.most_common()),
        "conversations": [{"proto": k[0], "a": _ep(k[1]), "b": _ep(k[2]), "packets": v[0], "bytes": v[1]}
                          for k, v in sorted(conv.items(), key=lambda kv: -kv[1][1])[:10]],
        "dns_queries": queries.most_common(15),
        "dns_failures": [{"name": n, "result": r, "count": c} for (n, r), c in failures.most_common(10)],
        "dns_servers": dns_servers.most_common(5),
        "dhcp": [{"type": DHCP_TYPES.get(p.get("dhcp.option.dhcp"), "?"), "server": p.get("dhcp.option.dhcp_server_id", ""),
                  "address": p.get("dhcp.ip.your", "")} for p in pkts if "dhcp" in p["_protos"]][:20],
        "tls_servers": Counter(p["tls.handshake.extensions_server_name"] for p in pkts
                               if "tls.handshake.extensions_server_name" in p).most_common(15),
        "http_plain": Counter(p.get("http.host", "?") for p in pkts if p.get("http.request")).most_common(10),
        "tcp_resets": sum(1 for p in pkts if p.get("tcp.flags.reset")),
        "tcp_retransmissions": sum(1 for p in pkts if p.get("tcp.analysis.retransmission")),
        "malformed": sum(1 for p in pkts if p.get("_malformed")),
        "duplicates": st.get("duplicates", 0),
    }


def _ep(e) -> str:
    host, port = e
    if port is None:
        return host
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def describe(s: dict) -> str:
    head = f"{s['packets']:,} packets"
    if s["filter"]:
        head += f" of {s['packets_in_file']:,} matched `{s['filter']}`"
    lines = [f"{Path(s['file']).name}: {head}, {s['bytes']:,} bytes over {s['seconds']:.1f} s."]
    if s["unsupported_fields"]:
        lines.append("I don't decode " + ", ".join(s["unsupported_fields"]) +
                     ", so those parts of the filter matched nothing here. Wireshark itself will apply them.")
    if s["protocols"]:
        lines.append("Protocols: " + ", ".join(f"{k} {v}" for k, v in list(s["protocols"].items())[:10]) + ".")
    if s["conversations"]:
        lines.append("Busiest conversations:")
        lines += [f"  - {c['proto'].upper()} {c['a']} <-> {c['b']}: {c['packets']} packets, {c['bytes']:,} bytes"
                  for c in s["conversations"][:5]]
    if s["dns_queries"]:
        lines.append("Most looked-up names: " + ", ".join(f"{n} ({c})" for n, c in s["dns_queries"][:8]) + ".")
    if s["dns_servers"]:
        lines.append("DNS servers asked: " + ", ".join(f"{h} ({c})" for h, c in s["dns_servers"]) + ".")
    if s["dns_failures"]:
        lines.append("Failed lookups: " + ", ".join(f"{f['name']} ({f['result']}, {f['count']}x)" for f in s["dns_failures"][:6]) + ".")
    if s["dhcp"]:
        lines.append("DHCP: " + ", ".join(f"{d['type']}" + (f" from {d['server']}" if d["server"] else "") +
                                          (f" giving {d['address']}" if d["address"] not in ("", "0.0.0.0") else "")
                                          for d in s["dhcp"][:6]) + ".")
    if s["tls_servers"]:
        lines.append("Encrypted (TLS) connections to: " + ", ".join(f"{n} ({c})" for n, c in s["tls_servers"][:8]) + ".")
    if s["http_plain"]:
        lines.append("Unencrypted HTTP requests to: " + ", ".join(f"{n} ({c})" for n, c in s["http_plain"][:6]) +
                     ". Anything sent there can be read on the network.")
    health = []
    if s["tcp_retransmissions"]:
        health.append(f"{s['tcp_retransmissions']} TCP retransmissions (lost or slow packets)")
    if s["tcp_resets"]:
        health.append(f"{s['tcp_resets']} TCP resets (connections refused or cut)")
    if s["malformed"]:
        health.append(f"{s['malformed']} packets I couldn't fully decode")
    if health:
        lines.append("Worth a look: " + "; ".join(health) + ".")
    if s.get("duplicates"):
        lines.append(f"Left out {s['duplicates']} duplicate copies (Windows' pktmon logs one packet at several points).")
    lines.append("This comes from packet headers only; encrypted content isn't read.")
    return "\n".join(lines)


def report(path: str, display_filter: str = "") -> str:
    from pacman_ai.paths import user_path
    try:
        return describe(summarize(user_path(path), display_filter))
    except CaptureError as e:
        return f"Couldn't read that capture: {e}"
    except OSError as e:
        return f"Couldn't open that capture: {e}"

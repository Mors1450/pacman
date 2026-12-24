"""Wireshark display-filter helper and saved filter library (blueprint 429).

* `build(text)`: plain words -> a display filter ("dns failures", "traffic to 10.0.0.5 but not port 22"). Words it can't map
  are reported, never guessed.
* `check(expr)`: syntax check for the display-filter language (fields, == != > < >= <= contains matches in {..}, and/or/xor/
  not, parentheses, slices are refused). It catches the classic mistakes: a single '=', a bare value after 'or'
  ("tcp.port == 80 or 443") and capture-filter (BPF) syntax typed into the display-filter bar ("host 1.2.3.4"), which it
  translates. Fields it doesn't know are flagged as unchecked, not wrong: Wireshark has tens of thousands of fields.
* `evaluate(tree, packet)`: applies a checked filter to packets from winapp/pcapread.py (same field names).
* Library: save / list / delete named filters in the Pakman home (JSON), plus built-in starters.
"""
from __future__ import annotations

import ipaddress
import json
import re
import time

KNOWN = {
    # field: kind (num, ip, ip6, mac, str, bool, proto)
    "frame": "proto", "frame.len": "num", "frame.cap_len": "num", "frame.time_epoch": "num", "frame.number": "num",
    "frame.time_delta": "num", "frame.protocols": "str",
    "eth": "proto", "eth.src": "mac", "eth.dst": "mac", "eth.addr": "mac", "eth.type": "num",
    "vlan": "proto", "vlan.id": "num", "arp": "proto", "arp.opcode": "num", "arp.src.proto_ipv4": "ip",
    "arp.dst.proto_ipv4": "ip", "arp.duplicate-address-detected": "proto",
    "ip": "proto", "ip.src": "ip", "ip.dst": "ip", "ip.addr": "ip", "ip.ttl": "num", "ip.proto": "num", "ip.len": "num",
    "ip.flags.mf": "bool", "ip.frag_offset": "num", "ip.host": "str", "ip.src_host": "str", "ip.dst_host": "str",
    "ipv6": "proto", "ipv6.src": "ip6", "ipv6.dst": "ip6", "ipv6.addr": "ip6", "ipv6.hlim": "num",
    "tcp": "proto", "tcp.port": "num", "tcp.srcport": "num", "tcp.dstport": "num", "tcp.len": "num", "tcp.stream": "num",
    "tcp.seq": "num", "tcp.ack": "num", "tcp.seq_raw": "num", "tcp.ack_raw": "num", "tcp.window_size": "num",
    "tcp.flags.syn": "bool", "tcp.flags.ack": "bool", "tcp.flags.reset": "bool", "tcp.flags.fin": "bool",
    "tcp.flags.push": "bool", "tcp.analysis.flags": "proto", "tcp.analysis.retransmission": "proto",
    "tcp.analysis.fast_retransmission": "proto", "tcp.analysis.duplicate_ack": "proto", "tcp.analysis.zero_window": "proto",
    "tcp.analysis.window_update": "proto", "tcp.analysis.lost_segment": "proto", "tcp.time_delta": "num",
    "udp": "proto", "udp.port": "num", "udp.srcport": "num", "udp.dstport": "num", "udp.length": "num", "udp.stream": "num",
    "icmp": "proto", "icmp.type": "num", "icmp.code": "num", "icmpv6": "proto", "icmpv6.type": "num", "icmpv6.code": "num",
    "dns": "proto", "dns.qry.name": "str", "dns.qry.type": "num", "dns.flags.response": "bool", "dns.flags.rcode": "num",
    "dns.a": "ip", "dns.aaaa": "ip6", "dns.count.answers": "num", "dns.time": "num", "mdns": "proto", "llmnr": "proto",
    "dhcp": "proto", "dhcp.option.dhcp": "num", "dhcp.option.hostname": "str", "dhcp.option.dhcp_server_id": "ip",
    "dhcp.ip.your": "ip", "dhcpv6": "proto",
    "tls": "proto", "tls.handshake.type": "num", "tls.handshake.extensions_server_name": "str", "tls.record.version": "num",
    "tls.alert_message": "proto", "ssl": "proto", "quic": "proto",
    "http": "proto", "http.request": "proto", "http.response": "proto", "http.host": "str", "http.request.method": "str",
    "http.request.uri": "str", "http.response.code": "num", "http.user_agent": "str", "http2": "proto",
    "smb": "proto", "smb2": "proto", "ntp": "proto", "ssdp": "proto", "nbns": "proto", "kerberos": "proto", "ldap": "proto",
    "rdp": "proto", "ssh": "proto", "ftp": "proto", "smtp": "proto", "imap": "proto", "pop": "proto", "snmp": "proto",
    "stp": "proto", "lldp": "proto", "cdp": "proto", "igmp": "proto", "wol": "proto",
}
# fields winapp/pcapread.py fills in (others can be checked but not applied here)
DECODED = {"frame", "frame.len", "frame.cap_len", "frame.time_epoch", "eth", "eth.src", "eth.dst", "eth.addr", "eth.type", "vlan",
           "vlan.id", "arp", "arp.opcode", "arp.src.proto_ipv4", "arp.dst.proto_ipv4", "ip", "ip.src", "ip.dst", "ip.addr",
           "ip.ttl", "ip.proto", "ipv6", "ipv6.src", "ipv6.dst", "ipv6.addr", "ipv6.hlim", "tcp", "tcp.port", "tcp.srcport",
           "tcp.dstport", "tcp.len", "tcp.seq_raw", "tcp.ack_raw", "tcp.flags.syn", "tcp.flags.ack", "tcp.flags.reset",
           "tcp.flags.fin", "tcp.flags.push", "tcp.analysis.retransmission", "udp", "udp.port", "udp.srcport", "udp.dstport",
           "udp.length", "icmp", "icmp.type", "icmp.code", "icmpv6", "icmpv6.type", "icmpv6.code", "dns", "dns.qry.name",
           "dns.qry.type", "dns.flags.response", "dns.flags.rcode", "dns.a", "dns.aaaa", "dns.count.answers", "dhcp",
           "dhcp.option.dhcp", "dhcp.option.hostname", "dhcp.option.dhcp_server_id", "dhcp.ip.your", "tls",
           "tls.handshake.type", "tls.handshake.extensions_server_name", "quic", "http", "http.request", "http.response",
           "http.host", "http.request.method", "http.request.uri", "http.response.code"}
OPS = {"==": "==", "eq": "==", "!=": "!=", "ne": "!=", ">": ">", "gt": ">", "<": "<", "lt": "<", ">=": ">=", "ge": ">=",
       "<=": "<=", "le": "<=", "contains": "contains", "matches": "matches", "~": "matches", "in": "in", "===": "==",
       "!==": "!=", "any_eq": "==", "all_ne": "!="}
STARTERS = {
    "DNS failures": "dns.flags.response == 1 && dns.flags.rcode != 0",
    "TCP problems": "tcp.analysis.flags && !tcp.analysis.window_update",
    "Connection attempts": "tcp.flags.syn == 1 && tcp.flags.ack == 0",
    "Resets": "tcp.flags.reset == 1",
    "TLS server names": "tls.handshake.type == 1",
    "Plain HTTP requests": "http.request",
    "DHCP": "dhcp",
    "Hide noise": "!(arp || ssdp || mdns || llmnr || nbns || stp || lldp)",
}
_FIELD = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_\-]+)*$")
_TOKEN = re.compile(r'\s*(?:(?P<str>"(?:[^"\\]|\\.)*")|(?P<op>===|!==|==|!=|>=|<=|&&|\|\||\^\^|[()!<>{}~,=\[\]])|'
                    r"(?P<word>[A-Za-z0-9_.:/\-]+))")


class FilterError(ValueError):
    pass


def _tokens(expr: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    s = expr.strip()
    while pos < len(s):
        m = _TOKEN.match(s, pos)
        if not m or m.end() == pos:
            raise FilterError(f"I don't understand '{s[pos:pos + 12]}' (position {pos + 1})")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
        while pos < len(s) and s[pos].isspace():
            pos += 1
    return out


# ------------------------------------------------------------------ parser
class _Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def word(self, *vals):
        k, v = self.peek()
        return v is not None and (v.lower() in vals if k == "word" else v in vals)

    def parse(self):
        if not self.t:
            raise FilterError("the filter is empty")
        tree = self.or_()
        if self.i < len(self.t):
            k, v = self.peek()
            if k == "word" and not _FIELD.match(v.lower()):
                raise FilterError(f"'{v}' needs a field in front of it")
            raise FilterError(f"unexpected '{v}': join conditions with 'and' / 'or' (&& / ||)")
        return tree

    def or_(self):
        node = self.and_()
        while self.word("or", "||", "xor", "^^"):
            op = "xor" if self.take()[1].lower() in ("xor", "^^") else "or"
            self._bare_value_check(op)
            node = (op, node, self.and_())
        return node

    def and_(self):
        node = self.not_()
        while self.word("and", "&&"):
            self.take()
            self._bare_value_check("and")
            node = ("and", node, self.not_())
        return node

    def _bare_value_check(self, joiner):
        k, v = self.peek()
        if k == "str" or (k == "word" and (re.match(r"^[0-9]", v) or _is_addr(v))):
            raise FilterError(f"a bare value after '{joiner}' needs its field again, e.g. 'tcp.port == 80 {joiner} tcp.port == 443' "
                              "(or 'tcp.port in {80 443}')")

    def not_(self):
        if self.word("not", "!"):
            self.take()
            return ("not", self.not_())
        return self.primary()

    def primary(self):
        k, v = self.take()
        if v is None:
            raise FilterError("the filter ends too early")
        if v == "(":
            node = self.or_()
            if self.take()[1] != ")":
                raise FilterError("a '(' is never closed")
            return node
        if k != "word":
            raise FilterError(f"expected a field or protocol, got '{v}'")
        field = v.lower()
        if not _FIELD.match(field):
            raise FilterError(f"'{v}' isn't a field name (fields look like ip.addr or tcp.port)")
        if self.peek()[1] == "[":
            raise FilterError("slices like field[0:2] aren't supported by this helper; Wireshark accepts them")
        k2, v2 = self.peek()
        if v2 == "=":
            raise FilterError(f"use '==' to compare, not '=': {field} == ...")
        op = OPS.get(v2.lower() if k2 == "word" and v2 else v2) if v2 is not None and k2 in ("op", "word") else None
        if op is None:
            return ("has", field)
        self.take()
        if op == "in":
            if self.take()[1] != "{":
                raise FilterError("'in' takes a set: tcp.port in {80 443 8080}")
            vals = []
            while True:
                kk, vv = self.take()
                if vv is None:
                    raise FilterError("a '{' set is never closed")
                if vv == "}":
                    break
                if vv == ",":
                    continue
                if kk == "word" and vv.count("..") == 1 and not vv.startswith(".."):
                    lo, hi = vv.split("..")
                    vals.append(("range", _value(field, lo), _value(field, hi)))
                else:
                    vals.append(_value(field, vv[1:-1] if kk == "str" else vv, quoted=kk == "str"))
            if not vals:
                raise FilterError("the set after 'in' is empty")
            return ("in", field, vals)
        kv, vv = self.take()
        if vv is None or kv == "op":
            raise FilterError(f"'{field} {v2}' needs a value after it")
        raw = vv[1:-1] if kv == "str" else vv
        if op in ("contains", "matches"):
            if op == "matches":
                try:
                    re.compile(raw)
                except re.error as e:
                    raise FilterError(f"the pattern after 'matches' isn't valid: {e}") from None
            return (op, field, raw)
        return ("cmp", op, field, _value(field, raw, quoted=kv == "str"))


def _is_addr(v: str) -> bool:
    try:
        ipaddress.ip_network(v, strict=False)
        return True
    except ValueError:
        return bool(re.match(r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", v, re.I))


def _value(field: str, raw: str, quoted: bool = False):
    kind = KNOWN.get(field)
    if kind in ("num", "bool"):
        try:
            return int(raw, 0) if not re.match(r"^\d+\.\d+$", raw) else float(raw)
        except ValueError:
            if raw.lower() in ("true", "false") and kind == "bool":
                return int(raw.lower() == "true")
            raise FilterError(f"{field} takes a number, not '{raw}'") from None
    if kind in ("ip", "ip6"):
        try:
            return ("net", ipaddress.ip_network(raw, strict=False))
        except ValueError:
            if quoted or not re.match(r"^[A-Za-z][A-Za-z0-9.\-]*$", raw):
                raise FilterError(f"{field} takes an address like 192.168.1.10 or 10.0.0.0/8, not '{raw}'") from None
            return ("name", raw)                       # Wireshark resolves host names; we can't here
    if kind == "mac":
        if not re.match(r"^([0-9a-f]{2}[:\-.]){5}[0-9a-f]{2}$", raw, re.I):
            raise FilterError(f"{field} takes a MAC address like aa:bb:cc:dd:ee:ff, not '{raw}'")
        return raw.lower().replace("-", ":").replace(".", ":")
    if re.match(r"^-?\d+$", raw) and not quoted:
        return int(raw)
    return raw


_BPF = re.compile(r"^\s*(?:(src|dst)\s+)?(host|net|port|portrange)\s+(\S+)\s*$|^\s*(tcp|udp)\s+port\s+(\d+)\s*$", re.I)


def _from_capture_syntax(expr: str) -> str | None:
    parts = re.split(r"\s+(and|or)\s+", expr.strip(), flags=re.I)
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            out.append("&&" if part.lower() == "and" else "||")
            continue
        neg = False
        if re.match(r"^\s*not\s+", part, re.I):
            neg, part = True, re.sub(r"^\s*not\s+", "", part, flags=re.I)
        m = _BPF.match(part)
        if not m:
            return None
        if m.group(4):
            f = f"{m.group(4).lower()}.port == {m.group(5)}"
        else:
            direction, kind, val = (m.group(1) or "").lower(), m.group(2).lower(), m.group(3)
            if kind in ("host", "net"):
                fam = "ipv6" if ":" in val else "ip"
                f = f"{fam}.{'src' if direction == 'src' else 'dst' if direction == 'dst' else 'addr'} == {val}"
            elif kind == "port":
                f = f"tcp.port == {val} || udp.port == {val}" if not direction else \
                    f"tcp.{direction}port == {val} || udp.{direction}port == {val}"
                f = f"({f})"
            else:
                lo, _, hi = val.partition("-")
                f = f"(tcp.port in {{{lo}..{hi}}} || udp.port in {{{lo}..{hi}}})"
        out.append(f"!({f})" if neg else f)
    return " ".join(out)


def check(expr: str) -> dict:
    """{'ok', 'filter', 'error', 'hint', 'unknown_fields', 'tree'}"""
    expr = (expr or "").strip()
    res = {"ok": False, "filter": expr, "error": "", "hint": "", "unknown_fields": [], "tree": None}
    if re.match(r"^\s*(?:not\s+)?(?:(?:src|dst)\s+)?(?:host|net|port|portrange)\s", expr, re.I) or \
            re.match(r"^\s*(?:tcp|udp)\s+port\s+\d+", expr, re.I):
        translated = _from_capture_syntax(expr)
        res["error"] = "that's capture-filter (BPF) syntax, which only works in the capture options, not the display-filter bar"
        if translated:
            res["hint"] = f"as a display filter: {translated}"
        return res
    try:
        tree = _Parser(_tokens(expr)).parse()
    except FilterError as e:
        res["error"] = str(e)
        return res
    res.update(ok=True, tree=tree, unknown_fields=sorted({f for f in _fields(tree) if f not in KNOWN}))
    return res


def _fields(tree):
    if tree[0] in ("and", "or", "xor"):
        yield from _fields(tree[1])
        yield from _fields(tree[2])
    elif tree[0] == "not":
        yield from _fields(tree[1])
    elif tree[0] == "cmp":
        yield tree[2]
    else:
        yield tree[1]


def unsupported_fields(tree) -> list[str]:
    return sorted({f for f in _fields(tree) if f not in DECODED})


# ------------------------------------------------------------------ evaluation against pcapread packets
def _vals(p: dict, field: str) -> list:
    v = p.get(field)
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _eq(a, b) -> bool:
    if isinstance(b, tuple) and b[0] == "net":
        try:
            return ipaddress.ip_address(a) in b[1]
        except ValueError:
            return False
    if isinstance(b, tuple) and b[0] == "range":
        return isinstance(a, (int, float)) and b[1] <= a <= b[2]
    if isinstance(b, tuple) and b[0] == "name":
        return False
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower() if a.count(":") == 5 else a == b
    return a == b


def evaluate(tree, p: dict) -> bool:
    op = tree[0]
    if op == "and":
        return evaluate(tree[1], p) and evaluate(tree[2], p)
    if op == "or":
        return evaluate(tree[1], p) or evaluate(tree[2], p)
    if op == "xor":
        return evaluate(tree[1], p) != evaluate(tree[2], p)
    if op == "not":
        return not evaluate(tree[1], p)
    if op == "has":
        return tree[1] in p["_protos"] or tree[1] in p
    if op == "in":
        return any(_eq(a, b) for a in _vals(p, tree[1]) for b in tree[2])
    if op == "contains":
        return any(tree[2].lower() in str(a).lower() if isinstance(a, str) else False for a in _vals(p, tree[1]))
    if op == "matches":
        rx = re.compile(tree[2], re.I)
        return any(isinstance(a, str) and rx.search(a) for a in _vals(p, tree[1]))
    _, cmp, field, b = tree
    vals = _vals(p, field)
    if cmp == "==":
        return any(_eq(a, b) for a in vals)
    if cmp == "!=":                                    # Wireshark 3.6+: '!=' means 'not ==' over all values
        return not any(_eq(a, b) for a in vals)
    nums = [a for a in vals if isinstance(a, (int, float))]
    if not isinstance(b, (int, float)):
        return False
    return any({">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[cmp] for a in nums)


# ------------------------------------------------------------------ plain words -> filter
_IP = r"(?:\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?|[0-9a-f]*:[0-9a-f:]+(?:/\d{1,3})?)"
_HOST = r"(?:[a-z0-9][a-z0-9\-]*\.)+[a-z]{2,}"
PHRASES = [
    (r"^(?:failed |failing )?dns (?:failures?|errors?|problems?)$|^(?:failed|failing) (?:dns )?(?:lookups?|queries)$|^nxdomain$",
     lambda m: "dns.flags.response == 1 && dns.flags.rcode != 0"),
    (r"^dns(?: traffic| queries| lookups| requests)?$|^(?:name )?lookups$", lambda m: "dns"),
    (r"^dhcp(?: traffic)?$|^(?:ip )?address (?:requests|leases)$", lambda m: "dhcp"),
    (r"^arp(?: traffic)?$", lambda m: "arp"),
    (r"^(?:icmp|pings?)(?: traffic)?$", lambda m: "(icmp || icmpv6)"),
    (r"^(?:plain |unencrypted )?http(?: traffic| requests)?$|^unencrypted web(?: traffic)?$", lambda m: "http.request"),
    (r"^(?:tls|https|ssl)(?: handshakes?| hellos?)?$|^server names$|^sni$", lambda m: "tls.handshake.type == 1"),
    (r"^quic$", lambda m: "quic"),
    (r"^(?:tcp )?(?:syns?|connection attempts|new connections)$", lambda m: "tcp.flags.syn == 1 && tcp.flags.ack == 0"),
    (r"^(?:tcp )?(?:resets?|rsts?|refused connections)$", lambda m: "tcp.flags.reset == 1"),
    (r"^(?:tcp )?retransmissions?$|^(?:lost|dropped) packets$", lambda m: "tcp.analysis.retransmission"),
    (r"^tcp (?:problems|issues|errors)$", lambda m: "tcp.analysis.flags && !tcp.analysis.window_update"),
    (r"^(tcp|udp)(?: traffic)?$", lambda m: m.group(1)),
    (r"^(tcp|udp) port (\d{1,5})$", lambda m: f"{m.group(1)}.port == {m.group(2)}"),
    (r"^ports? (\d{1,5})(?:(?: to |-)(\d{1,5}))?$",
     lambda m: f"(tcp.port in {{{m.group(1)}..{m.group(2)}}} || udp.port in {{{m.group(1)}..{m.group(2)}}})" if m.group(2)
     else f"(tcp.port == {m.group(1)} || udp.port == {m.group(1)})"),
    (rf"^(?:traffic |packets )?(to|from|with|for|involving)? ?(?:ip |host |address |subnet |network )?({_IP})$",
     lambda m: _addr_filter(m.group(1), m.group(2))),
    (rf"^(?:traffic |packets |connections )?(?:to|for|with) ({_HOST})$",
     lambda m: f'(dns.qry.name contains "{m.group(1)}" || tls.handshake.extensions_server_name contains "{m.group(1)}" || '
               f'http.host contains "{m.group(1)}")'),
    (r"^(?:mac |device )?((?:[0-9a-f]{2}[:\-]){5}[0-9a-f]{2})$", lambda m: f"eth.addr == {m.group(1).lower().replace('-', ':')}"),
    (r"^(?:packets )?(?:bigger|larger|longer) than (\d+)(?: bytes)?$", lambda m: f"frame.len > {m.group(1)}"),
    (r"^(?:packets )?(?:smaller|shorter) than (\d+)(?: bytes)?$", lambda m: f"frame.len < {m.group(1)}"),
    (r"^(?:broadcast|chatty|background) noise$|^noise$", lambda m: "(arp || ssdp || mdns || llmnr || nbns || stp || lldp)"),
    (r"^(?:remote desktop|rdp)$", lambda m: "(rdp || tcp.port == 3389)"),
    (r"^ssh$", lambda m: "(ssh || tcp.port == 22)"),
    (r"^smb|file sharing$", lambda m: "(smb || smb2)"),
]


def _addr_filter(direction: str | None, addr: str) -> str:
    fam = "ipv6" if ":" in addr else "ip"
    field = {"to": "dst", "from": "src"}.get((direction or "").lower(), "addr")
    return f"{fam}.{field} == {addr}"


def _clause(text: str) -> str | None:
    t = re.sub(r"^(?:show(?: me)?|only|just|all|the|filter(?: for)?)\s+", "", text.strip().lower()).strip()
    t = re.sub(r"^(?:show(?: me)?|only|just|all|the)\s+", "", t)
    t = re.sub(r"\s+(?:traffic|packets)$", "", t) if not re.match(r"^(?:dns|dhcp|arp|http|tcp|udp|icmp)\s", t) else t
    for pat, make in PHRASES:
        m = re.match(pat, t, re.I)
        if m:
            return make(m)
    return None


def build(text: str) -> dict:
    """{'ok', 'filter', 'unknown': [words it couldn't map]}"""
    raw = (text or "").strip().rstrip(".?!")
    raw = re.sub(r"^(?:make|build|write|give me|what's|what is)(?: me)?(?: a)?(?: wireshark)?(?: display)? filter(?: for| that shows| to show)?\s*",
                 "", raw, flags=re.I)
    positives, negatives, unknown = [], [], []
    # split "a and b but not c, except d"
    pieces = re.split(r"\s*(?:,\s*)?\b(but not|except|excluding|without|and not|ignore|ignoring|hide|hiding)\b\s*|\s*,\s*|\s+\band\b\s+|\s+\bor\b\s+",
                      raw, flags=re.I)
    neg_next = False
    ors = bool(re.search(r"\bor\b", raw, re.I))
    for piece in pieces:
        if piece is None or not piece.strip():
            continue
        if re.fullmatch(r"but not|except|excluding|without|and not|ignore|ignoring|hide|hiding", piece.strip(), re.I):
            neg_next = True
            continue
        part, neg = piece.strip(), neg_next
        if re.match(r"^not\s+", part, re.I):
            neg, part = True, re.sub(r"^not\s+", "", part, flags=re.I)
        f = _clause(part)
        if f is None:
            unknown.append(part)
        else:
            (negatives if neg else positives).append(f)
    if unknown or not (positives or negatives):
        return {"ok": False, "filter": "", "unknown": unknown or [raw]}
    joiner = " || " if ors and not negatives else " && "
    pos = joiner.join(positives)
    if len(positives) > 1 and joiner == " || ":
        pos = f"({pos})"
    expr = " && ".join(([pos] if pos else []) + [f"!{n}" if n.startswith("(") else f"!({n})" for n in negatives])
    chk = check(expr)
    return {"ok": chk["ok"], "filter": expr, "unknown": [], "error": chk["error"]}


# ------------------------------------------------------------------ library
def _lib_path():
    from pacman_ai.paths import file
    return file("wireshark_filters.json")


def _load(path=None) -> dict:
    try:
        data = json.loads((path or _lib_path()).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(data: dict, path=None) -> None:
    p = path or _lib_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def save(name: str, expr: str, path=None) -> str:
    name = re.sub(r"\s+", " ", (name or "").strip())[:60]
    if not name:
        return "Give the filter a name to save it under."
    chk = check(expr)
    if not chk["ok"]:
        return f"Not saved: {chk['error']}." + (f" Try: {chk['hint']}" if chk["hint"] else "")
    data = _load(path)
    data[name] = {"filter": chk["filter"], "saved": int(time.time())}
    _store(data, path)
    note = f" (unchecked fields: {', '.join(chk['unknown_fields'])})" if chk["unknown_fields"] else ""
    return f"Saved '{name}': {chk['filter']}{note}"


def library(path=None) -> str:
    data = _load(path)
    lines = ["Your saved filters:"] + [f"  - {n}: {v['filter']}" for n, v in sorted(data.items())] if data else \
        ["No saved filters yet."]
    lines += ["Built-in starters:"] + [f"  - {n}: {f}" for n, f in STARTERS.items()]
    return "\n".join(lines)


def delete(name: str, path=None) -> str:
    data = _load(path)
    match = next((n for n in data if n.lower() == (name or "").strip().lower()), None)
    if not match:
        return f"No saved filter called '{name}'."
    del data[match]
    _store(data, path)
    return f"Deleted the saved filter '{match}'."


def get(name: str, path=None) -> str | None:
    data = _load(path)
    for n, v in data.items():
        if n.lower() == (name or "").strip().lower():
            return v["filter"]
    for n, f in STARTERS.items():
        if n.lower() == (name or "").strip().lower():
            return f
    return None


# ------------------------------------------------------------------ tool entry points
def make(text: str) -> str:
    r = build(text)
    if not r["ok"]:
        if r.get("error"):
            return f"I built `{r['filter']}` but it doesn't check out: {r['error']}"
        return ("I couldn't turn " + ", ".join(f"'{u}'" for u in r["unknown"]) + " into a filter. I know protocols (dns, dhcp, "
                "arp, http, tls, tcp, udp, icmp), addresses (to/from 10.0.0.5, subnets), ports, host names, SYNs, resets, "
                "retransmissions and packet sizes.")
    return f"Wireshark display filter: {r['filter']}"


def verify(expr: str) -> str:
    c = check(expr)
    if not c["ok"]:
        return f"That filter won't work: {c['error']}." + (f" Try: {c['hint']}" if c["hint"] else "")
    msg = f"That filter looks valid: {c['filter']}"
    if c["unknown_fields"]:
        msg += (f". I don't know {', '.join(c['unknown_fields'])}, so check the spelling; Wireshark turns the bar red for a "
                "field it doesn't have.")
    return msg


def resolve(text: str, path=None) -> str:
    """A saved filter's name, a display filter, or plain words -> a display filter ('' when empty). Invalid input is returned
    unchanged so the caller reports the real error."""
    text = (text or "").strip()
    if not text:
        return ""
    saved = get(text, path)
    if saved:
        return saved
    looks_written = bool(re.search(r"[=<>!&|.(]", text)) or " " not in text
    if looks_written and check(text)["ok"]:
        return text
    built = build(text)
    return built["filter"] if built["ok"] else text

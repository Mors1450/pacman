"""Public IP, RDAP (the modern WHOIS), ASN and approximate IP location (blueprint 421, 423).

* `my_public_ip()`: asks one public echo service (api.ipify.org) which address the internet sees for this PC.
* `rdap_ip(ip)`, `rdap_domain(name)`, `rdap_asn(n)`: registry records through the rdap.org bootstrap, which forwards to the
  registry that holds the record (ARIN, RIPE, Verisign, ...). Only network and registrar facts are shown; registrant
  names, postal addresses and phone numbers are left out even when a registry publishes them.
* `approx_location(ip)`: ipinfo.io's city/region/country and network owner (ASN). It is labelled APPROXIMATE every time:
  it shows where the network is registered or routed, typically city level or worse, and VPNs, mobile data and carrier NAT
  move it. Coordinates are never shown, so it can't be read as a person's precise location.
Every lookup goes through computer/web.fetch (public hosts only, redirects re-checked). Private, loopback and reserved
addresses are refused: they have no public record and asking would leak your network layout.
The services can be changed in config (`netlookup.rdap_base`, `netlookup.ip_echo`, `netlookup.geo_base`).
"""
from __future__ import annotations

import ipaddress
import json
import re

RDAP_BASE = "https://rdap.org"
IP_ECHO = "https://api.ipify.org?format=json"
GEO_BASE = "https://ipinfo.io"
_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)


class LookupError_(ValueError):
    pass


def _get_json(url: str, get=None) -> dict:
    if get is not None:
        body = get(url)
    else:
        from pacman_ai.computer.web import WebError, fetch
        body, msg = None, ""
        for _attempt in range(2):                          # a read-only lookup: one retry after a timeout is safe
            try:
                _final, _status, _h, body = fetch(url, timeout=12)
                break
            except WebError as e:
                msg = str(e)
                if "timed out" not in msg.lower():
                    break
        if body is None:
            if "HTTP 404" in msg:
                raise LookupError_("the registry has no record for that") from None
            if "HTTP 429" in msg:
                raise LookupError_("the lookup service is rate-limiting; try again in a minute") from None
            raise LookupError_(msg) from None
    try:
        data = json.loads(body)
    except ValueError:
        raise LookupError_("the service sent something that isn't JSON") from None
    if not isinstance(data, dict):
        raise LookupError_("unexpected reply from the service")
    return data


def _public_ip(text: str):
    try:
        ip = ipaddress.ip_address(text.strip().strip("[]"))
    except ValueError:
        raise LookupError_(f"'{text}' isn't an IP address") from None
    if not ip.is_global:
        kind = ("shared carrier-NAT" if ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10") else
                "documentation-only" if any(ip in ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")) else
                "private" if ip.is_private else "loopback" if ip.is_loopback else "link-local" if ip.is_link_local
                else "reserved")
        raise LookupError_(f"{ip} is a {kind} address: it has no public record (it only means something inside a network)")
    return ip


# ------------------------------------------------------------------ RDAP
def _events(obj: dict) -> dict:
    return {e.get("eventAction"): (e.get("eventDate") or "")[:10] for e in obj.get("events", []) if isinstance(e, dict)}


def _vcard(ent: dict) -> dict:
    card = ent.get("vcardArray") or []
    fields = card[1] if len(card) > 1 and isinstance(card[1], list) else []
    out: dict = {}
    for f in fields:
        if isinstance(f, list) and len(f) > 3 and f[0] not in out:
            v = f[3]
            out[f[0]] = " ".join(map(str, v)) if isinstance(v, list) else str(v)
    return out


def _org_entities(obj: dict, role: str) -> list[str]:
    """Organisation names for one role. A person's name, postal address or phone is never returned: an entity marked as an
    individual is skipped, and one with no kind only counts if it carries an explicit 'org' field."""
    out = []
    for ent in obj.get("entities", []) or []:
        if not isinstance(ent, dict) or role not in (ent.get("roles") or []):
            continue
        v = _vcard(ent)
        kind = v.get("kind", "").lower()
        if kind == "individual":
            continue
        name = v.get("org") or (v.get("fn") if kind in ("org", "group") else "")
        if name:
            out.append(name.strip())
    return list(dict.fromkeys(out))


def _abuse_email(obj: dict) -> str:
    for ent in obj.get("entities", []) or []:
        if not isinstance(ent, dict):
            continue
        card = ent.get("vcardArray") or []
        fields = card[1] if len(card) > 1 and isinstance(card[1], list) else []
        if "abuse" in (ent.get("roles") or []):
            mail = next((f[3] for f in fields if isinstance(f, list) and len(f) > 3 and f[0] == "email"), "")
            if mail:
                return str(mail)
        inner = _abuse_email(ent)
        if inner:
            return inner
    return ""


def rdap_ip(ip: str, get=None, base: str = RDAP_BASE) -> dict:
    addr = _public_ip(ip)
    d = _get_json(f"{base}/ip/{addr}", get)
    return {"ip": str(addr), "network": f"{d.get('startAddress', '?')} - {d.get('endAddress', '?')}",
            "name": d.get("name", ""), "handle": d.get("handle", ""), "country": d.get("country", ""),
            "type": d.get("type", ""), "owner": ", ".join(_org_entities(d, "registrant")),
            "abuse": _abuse_email(d), "registered": _events(d).get("registration", ""),
            "updated": _events(d).get("last changed", ""), "source": d.get("port43", "") or base}


def rdap_domain(name: str, get=None, base: str = RDAP_BASE) -> dict:
    name = name.strip().lower().rstrip(".")
    name = re.sub(r"^https?://", "", name).split("/")[0]
    if not _DOMAIN.match(name):
        raise LookupError_(f"'{name}' doesn't look like a domain name")
    d = _get_json(f"{base}/domain/{name}", get)
    ev = _events(d)
    return {"domain": d.get("ldhName", name).lower(), "registrar": ", ".join(_org_entities(d, "registrar")),
            "created": ev.get("registration", ""), "expires": ev.get("expiration", ""), "updated": ev.get("last changed", ""),
            "status": [s for s in d.get("status", []) if isinstance(s, str)],
            "nameservers": [n.get("ldhName", "").lower() for n in d.get("nameservers", []) if isinstance(n, dict)],
            "dnssec": bool((d.get("secureDNS") or {}).get("delegationSigned")), "abuse": _abuse_email(d)}


def rdap_asn(asn: str, get=None, base: str = RDAP_BASE) -> dict:
    m = re.match(r"^(?:as)?\s*(\d{1,10})$", str(asn).strip(), re.I)
    if not m:
        raise LookupError_(f"'{asn}' isn't an AS number (like AS15169)")
    d = _get_json(f"{base}/autnum/{m.group(1)}", get)
    return {"asn": f"AS{m.group(1)}", "name": d.get("name", ""), "country": d.get("country", ""),
            "owner": ", ".join(_org_entities(d, "registrant")), "abuse": _abuse_email(d),
            "registered": _events(d).get("registration", "")}


# ------------------------------------------------------------------ public IP and approximate location
def my_public_ip(get=None, echo: str = IP_ECHO) -> str:
    d = _get_json(echo, get)
    return str(_public_ip(str(d.get("ip", ""))))


def approx_location(ip: str, get=None, base: str = GEO_BASE) -> dict:
    addr = _public_ip(ip)
    d = _get_json(f"{base}/{addr}/json", get)
    if d.get("bogon"):
        raise LookupError_(f"{addr} isn't routed on the public internet")
    org = str(d.get("org", ""))
    m = re.match(r"^(AS\d+)\s+(.*)$", org)
    return {"ip": str(addr), "city": d.get("city", ""), "region": d.get("region", ""), "country": d.get("country", ""),
            "asn": m.group(1) if m else "", "network_owner": m.group(2) if m else org, "hostname": d.get("hostname", ""),
            "anycast": bool(d.get("anycast"))}


CAVEAT = ("Approximate: this is where the network is registered or routed, usually city level or worse. VPNs, mobile data, "
          "carrier NAT and cloud providers move it, so it is not anyone's precise location.")


def _place(loc: dict) -> str:
    return ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x) or "unknown"


# ------------------------------------------------------------------ tool entry points
def report_ip(ip: str = "", get=None) -> str:
    try:
        mine = not (ip or "").strip() or (ip or "").strip().lower() in ("me", "my", "mine", "my ip", "this pc")
        target = my_public_ip(get) if mine else str(_public_ip(ip.strip()))
        lines = [f"{'Your public IP' if mine else 'IP'}: {target}"]
        try:
            loc = approx_location(target, get)
            lines.append(f"Approximate area: {_place(loc)}" + (" (anycast: served from many places)" if loc["anycast"] else ""))
            if loc["network_owner"]:
                lines.append(f"Network: {loc['network_owner']}" + (f" ({loc['asn']})" if loc["asn"] else ""))
        except LookupError_ as e:
            lines.append(f"Location lookup failed: {e}")
        try:
            r = rdap_ip(target, get)
            reg = f"Registry record: {r['name'] or r['handle']} {r['network']}"
            if r["owner"]:
                reg += f", held by {r['owner']}"
            if r["country"]:
                reg += f", country {r['country']}"
            lines.append(reg)
            if r["abuse"]:
                lines.append(f"Abuse contact: {r['abuse']}")
        except LookupError_ as e:
            lines.append(f"Registry lookup failed: {e}")
        lines.append(CAVEAT)
        return "\n".join(lines)
    except LookupError_ as e:
        return f"Couldn't look that up: {e}"


def report_domain(name: str, get=None) -> str:
    try:
        d = rdap_domain(name, get)
    except LookupError_ as e:
        return f"Couldn't look up {name}: {e}"
    lines = [f"{d['domain']}:"]
    if d["registrar"]:
        lines.append(f"  Registrar: {d['registrar']}")
    for label, key in (("Registered", "created"), ("Expires", "expires"), ("Last changed", "updated")):
        if d[key]:
            lines.append(f"  {label}: {d[key]}")
    if d["nameservers"]:
        lines.append("  Name servers: " + ", ".join(d["nameservers"][:6]))
    if d["status"]:
        lines.append("  Status: " + ", ".join(d["status"][:6]))
    lines.append(f"  DNSSEC: {'signed' if d['dnssec'] else 'not signed'}")
    if d["abuse"]:
        lines.append(f"  Abuse contact: {d['abuse']}")
    lines.append("Source: the domain's registry over RDAP. Registrant personal details are not shown.")
    return "\n".join(lines)


def report_asn(asn: str, get=None) -> str:
    try:
        a = rdap_asn(asn, get)
    except LookupError_ as e:
        return f"Couldn't look up {asn}: {e}"
    parts = [f"{a['asn']}: {a['name'] or '?'}"]
    if a["owner"]:
        parts.append(f"held by {a['owner']}")
    if a["country"]:
        parts.append(f"country {a['country']}")
    if a["registered"]:
        parts.append(f"registered {a['registered']}")
    out = ", ".join(parts) + "."
    return out + (f" Abuse contact: {a['abuse']}." if a["abuse"] else "")

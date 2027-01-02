"""'Check my website' (blueprint 420/421, and for the user's business sites): is it up, how fast, is the HTTPS certificate
valid and when does it expire, does http:// go to https://, which security headers are missing, and what the domain points to.

Read-only: one DNS lookup, one TLS handshake, and at most two GET requests (http and https) that don't send cookies or
credentials, follow at most 5 redirects and read at most 64 KB. Page content is never interpreted; only status, timing and
headers are used. check() takes small injectable pieces so every verdict is tested without the network."""
from __future__ import annotations

import datetime as dt
import socket
import ssl
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

HEADERS = {   # header -> what it protects against, in plain words
    "strict-transport-security": "forces browsers to always use HTTPS (HSTS)",
    "content-security-policy": "limits which scripts can run (helps stop injected code)",
    "x-content-type-options": "stops browsers guessing file types (set to nosniff)",
    "referrer-policy": "controls how much of your URLs other sites see",
}


def host_of(target: str) -> str:
    t = str(target or "").strip()
    if "://" not in t:
        t = "https://" + t
    host = (urlsplit(t).hostname or "").strip(".").lower()
    if not host or len(host) > 253 or any(c.isspace() for c in host):
        raise ValueError(f"'{target}' isn't a website address")
    return host


def cert_info(host: str, port: int = 443, timeout: float = 8.0) -> dict:
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            c = s.getpeercert()
            return {"ok": True, "version": s.version(), "not_after": c.get("notAfter", ""),
                    "issuer": dict(x[0] for x in c.get("issuer", ()) if x).get("organizationName", ""),
                    "names": [v for k, v in c.get("subjectAltName", ()) if k == "DNS"][:20]}
    except ssl.SSLCertVerificationError as e:
        return {"ok": False, "error": str(getattr(e, "verify_message", "") or e)[:160]}
    except (OSError, ssl.SSLError) as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:160], "unreachable": True}


class _Redirects(urllib.request.HTTPRedirectHandler):     # no cookie handler is installed, so none are sent or kept
    max_redirections = 5


def fetch(url: str, timeout: float = 10.0) -> dict:
    opener = urllib.request.build_opener(_Redirects())
    req = urllib.request.Request(url, headers={"User-Agent": "Pakman site check (read-only)"}, method="GET")
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as r:
            r.read(65536)
            return {"status": r.status, "final": r.geturl(), "secs": time.monotonic() - t0,
                    "headers": {k.lower(): v for k, v in r.headers.items()}}
    except urllib.error.HTTPError as e:
        return {"status": e.code, "final": e.geturl() or url, "secs": time.monotonic() - t0, "headers": {k.lower(): v for k, v in (e.headers or {}).items()}}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"status": 0, "error": str(getattr(e, "reason", e))[:160], "secs": time.monotonic() - t0}


def addresses(host: str) -> list[str]:
    try:
        return sorted({i[4][0] for i in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})[:8]
    except OSError:
        return []


def explain(host: str, ips: list[str], cert: dict, https: dict, http: dict, today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    lines, problems = [f"Website check for {host}:"], 0
    if not ips:
        return f"{host} doesn't exist in DNS (no address). Check the spelling, or the domain's DNS records at your registrar."
    lines.append(f"- Points to {', '.join(ips)}.")
    st = https.get("status", 0)
    if st and st < 400:
        speed = https["secs"]
        lines.append(f"- UP: https answered {st} in {speed:.1f} s" + (" (slow - over 3 s)." if speed > 3 else "."))
        problems += speed > 3
    elif st:
        lines.append(f"- https answered with error {st}" + (" (the page doesn't exist)." if st == 404 else " (server error)." if st >= 500 else "."))
        problems += 1
    else:
        lines.append(f"- DOWN over https: {https.get('error', 'no answer')}.")
        problems += 1
    if cert.get("ok"):
        try:
            end = dt.datetime.strptime(cert["not_after"], "%b %d %H:%M:%S %Y %Z").date()
            days = (end - today).days
            lines.append(f"- HTTPS certificate is valid ({cert.get('version', 'TLS')}, issued by {cert.get('issuer') or 'unknown'}), expires "
                         f"{end.isoformat()} - {days} days left" + (". RENEW IT SOON." if days < 14 else "."))
            problems += days < 14
        except (KeyError, ValueError):
            lines.append("- HTTPS certificate is valid.")
    elif not cert.get("unreachable"):
        lines.append(f"- HTTPS certificate PROBLEM: {cert.get('error')}. Visitors will see a security warning.")
        problems += 1
    hs = http.get("status", 0)
    if hs and str(http.get("final", "")).startswith("https://"):
        lines.append("- http:// correctly sends visitors to https://.")
    elif hs:
        lines.append("- http:// does NOT redirect to https:// - visitors who type the plain address stay unencrypted.")
        problems += 1
    if st and st < 400:
        missing = [h for h in HEADERS if h not in (https.get("headers") or {})]
        if missing:
            lines.append("- Missing security headers: " + "; ".join(f"{h} ({HEADERS[h]})" for h in missing) + ".")
    lines.append("Looks healthy." if not problems else f"{problems} thing(s) to fix above.")
    return "\n".join(lines)


def check(target: str) -> str:
    host = host_of(target)
    ips = addresses(host)
    if not ips:
        return explain(host, [], {}, {}, {})
    return explain(host, ips, cert_info(host), fetch(f"https://{host}/"), fetch(f"http://{host}/"))

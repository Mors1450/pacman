"""API testing against the user's OWN endpoints (blueprint 606): "test my API at localhost:5000/health".

* Allowed hosts: this PC (localhost, 127.0.0.1, ::1, *.localhost, *.test) or a public host. LAN and other private addresses are
  refused, because they're someone else's devices unless the user says otherwise, and there's no way to say so here yet.
* GET and HEAD only read. POST, PUT, PATCH and DELETE can change data on the server, so the tool asks first (see its risk rule)
  and sends only the JSON body the user gave.
* No redirects are followed to another host. Responses are DATA: status, time, the main headers and a body preview
  (pretty JSON when it is JSON). Authorization headers and cookies are never sent or shown.
"""
from __future__ import annotations

import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request

READ = ("GET", "HEAD")
WRITE = ("POST", "PUT", "PATCH", "DELETE")
SHOW_HEADERS = ("content-type", "content-length", "server", "cache-control", "location", "x-request-id", "allow")


def is_local(host: str) -> bool:
    h = (host or "").lower().strip("[]")
    if h in ("localhost",) or h.endswith((".localhost", ".test")):
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def check(url: str) -> str:
    from ..computer.web import is_public_host
    u = urllib.parse.urlsplit(url if "://" in url else "http://" + url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("give an http(s) address, e.g. http://localhost:5000/health")
    if not is_local(u.hostname) and not is_public_host(u.hostname):
        raise PermissionError(f"{u.hostname} is a private network address - Pakman only tests this PC's servers or public ones")
    return urllib.parse.urlunsplit(u)


class _NoCrossHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            return None                                   # report the redirect instead of following it to another host
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def call(url: str, method: str = "GET", body: str = "", timeout: float = 15, opener=None) -> str:
    method = (method or "GET").upper()
    if method not in READ + WRITE:
        raise ValueError("method must be GET, HEAD, POST, PUT, PATCH or DELETE")
    url = check(url)
    data = None
    headers = {"User-Agent": "Pakman-API-test", "Accept": "application/json, text/plain;q=0.9, */*;q=0.5"}
    if body:
        if method in READ:
            raise ValueError("GET and HEAD don't send a body")
        try:
            data = json.dumps(json.loads(body)).encode()
        except ValueError:
            raise ValueError("the body must be JSON, e.g. {\"name\": \"test\"}") from None
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    op = opener or urllib.request.build_opener(_NoCrossHost)
    t0 = time.perf_counter()
    try:
        r = op.open(req, timeout=timeout)
        status, hdrs, raw = r.status, r.headers, r.read(200_000)
    except urllib.error.HTTPError as e:
        status, hdrs, raw = e.code, e.headers, e.read(200_000)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        return f"{method} {url} failed: {reason} (is the server running? say 'what's running on port N')"
    ms = (time.perf_counter() - t0) * 1000
    out = [f"{method} {url} -> {status} in {ms:.0f} ms"]
    for k in SHOW_HEADERS:
        if hdrs.get(k):
            out.append(f"  {k}: {hdrs.get(k)[:120]}")
    text = raw.decode("utf-8", "replace")
    if "json" in (hdrs.get("content-type") or "") or text.lstrip()[:1] in ("{", "["):
        try:
            text = json.dumps(json.loads(text), indent=2)
        except ValueError:
            pass
    if method != "HEAD":
        out.append(("Body:\n" + text[:3000]) if text.strip() else "(empty body)")
    return "\n".join(out)


def risk(args: dict) -> tuple[int, str]:
    m = str(args.get("method") or "GET").upper()
    if m in WRITE:
        return 3, f"sends {m} to {str(args.get('url', ''))[:80]} (it can change data on that server)"
    return 1, "reads an API endpoint"

"""The phone companion on your own Wi-Fi: a small HTTPS page Pakman serves to paired phones.

OFF by default. When you turn it on (Phone page) it binds to this PC's private LAN address only (never 0.0.0.0, never a public
address), answers only clients from private address ranges, and uses its own self-signed certificate (tls.py). Nothing is
forwarded through your router: this is NOT reachable from the internet unless you deliberately forward the port (don't).

What a paired phone can do: see status, tasks and notifications; send a request that runs through the NORMAL orchestrator and
Guardian (source "phone", with the remote policy in policy.py on top); approve or deny approvals bound to one exact pending
action; press Emergency Stop; unpair itself or revoke every phone (panic). It can't resume after an Emergency Stop, can't run a
shell, admin, sandbox or secret action, and can't change Pakman's settings.
"""
from __future__ import annotations

import ipaddress
import json
import secrets
import socket
import ssl
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ... import paths
from ...util import redact, short
from . import tls
from .approvals import ApprovalHub, RemoteApprover
from .auth import AuthError, DeviceStore, Lockout, PairingCode, RateLimit, Sessions, clean_name
from .policy import args_digest, can_approve_remotely

UI = Path(__file__).resolve().parent.parent.parent / "winapp" / "ui"
STATIC = {"/": ("phone.html", "text/html; charset=utf-8"), "/phone.js": ("phone.js", "text/javascript; charset=utf-8"),
          "/phone.css": ("phone.css", "text/css; charset=utf-8")}
MAX_BODY = 16 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
DEFAULT_PORT = 8766


class CompanionError(Exception):
    pass


def lan_ip() -> str:
    """This PC's address on the local network (the one the default route uses). Sends nothing."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def private_peer(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return a.is_private and not a.is_unspecified and not a.is_multicast


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False                                         # never share the port with another listener
    request_queue_size = 16

    def handle_error(self, request, client_address):                     # TLS junk / dropped phones: no tracebacks on stderr
        pass


class RemoteCompanion:
    def __init__(self, app, clock=time.time):
        self.app, self.cfg, self.clock = app, app.cfg, clock
        self.store = DeviceStore(paths.file("companion_devices.json"), clock=clock)
        self.pairing = PairingCode(clock=clock)
        self.sessions = Sessions(skew=float(self.cfg.get("remote.skew", 60)), clock=clock)
        self.lockout = Lockout(clock=clock)
        self.rate = RateLimit(int(self.cfg.get("remote.rate_per_minute", 120)), clock=clock)
        self.ask_rate = RateLimit(int(self.cfg.get("remote.asks_per_minute", 6)), clock=clock)
        self.approvals = ApprovalHub(self.cfg, app.audit, app.bus, clock=clock)
        self.approvals.active = self.active
        self.requests: dict[str, dict] = {}
        self._busy: set[str] = set()
        self.notes: deque = deque(maxlen=40)
        self._srv: _Server | None = None
        self.host, self.port, self.fp = "", 0, ""
        self._lock = threading.Lock()
        app.bus.subscribe(self._on_event)

    # ---------------------------------------------------------- devices (shared with the Telegram bot)
    def active(self, device: str) -> bool:
        if device.startswith("tg-"):
            try:
                return int(device[3:]) in [int(x) for x in (self.cfg.get("phone.chat_ids") or [])]
            except ValueError:
                return False
        return self.store.active(device)

    def devices(self) -> list[dict]:
        out = self.store.list()
        known = {d["id"] for d in out}
        for cid in self.cfg.get("phone.chat_ids") or []:                 # chats paired before devices were recorded
            if f"tg-{cid}" not in known:
                out.append({"id": f"tg-{cid}", "name": f"Telegram chat ...{str(cid)[-4:]}", "kind": "telegram",
                            "paired": None, "last_seen": None, "revoked": None})
        for d in out:
            d["sessions"] = self.sessions.count(d["id"])
        return out

    def revoke(self, device: str, why: str = "pc") -> bool:
        device = str(device or "")
        hit = False
        if device.startswith("tg-"):
            try:
                cid = int(device[3:])
            except ValueError:
                return False
            ids = [int(x) for x in (self.cfg.get("phone.chat_ids") or [])]
            if cid in ids:
                self.cfg.set("phone.chat_ids", [x for x in ids if x != cid])
                hit = True
        hit = self.store.revoke(device) or hit
        self.sessions.drop_device(device)
        self.approvals.deny_all(device, "device revoked")
        if hit:
            self.app.audit.log("companion_revoked", device=device, by=why)
        return hit

    def revoke_all(self, why: str = "pc") -> int:
        ids = {d["id"] for d in self.devices()}
        n = sum(1 for d in ids if self.revoke(d, why))
        self.cfg.set("phone.chat_ids", [])
        self.sessions.drop_all()
        self.approvals.deny_all(None, "revoke all")
        self.pairing.cancel()
        self.app.audit.log("companion_panic", revoked=n, by=why)
        return n

    # ---------------------------------------------------------- emergency stop
    def emergency_stop(self, device: str) -> None:
        a = self.app
        a.guardian.emergency_stop(f"phone {device}")
        for fn in (a.orchestrator.cancel_all, a.broker.cancel_all):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        self.approvals.deny_all(None, "emergency stop")

    def _on_event(self, ev: dict) -> None:
        k = ev.get("kind")
        if k == "estop":
            self.approvals.deny_all(None, "emergency stop")
        if k in ("notify", "estop", "resume", "alert", "reminder"):
            text = ev.get("message") or ev.get("text") or ev.get("reason") or ""
            self.notes.append({"ts": round(ev.get("ts", self.clock()), 1), "kind": k,
                               "title": short(redact(str(ev.get("title") or k)), 80), "text": short(redact(str(text)), 300)})

    # ---------------------------------------------------------- lifecycle
    def running(self) -> bool:
        return self._srv is not None

    def url(self) -> str:
        return f"https://{self.host}:{self.port}/" if self._srv else ""

    def start(self) -> dict:
        with self._lock:
            if self._srv:
                return self.state()
            if not self.cfg.get("remote.enabled", False):
                raise CompanionError("the phone companion is off")
            host = str(self.cfg.get("remote.bind", "") or "") or lan_ip()
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                raise CompanionError("couldn't find this PC's Wi-Fi/Ethernet address (are you connected to a network?)") from None
            if ip.version != 4 or not ip.is_private or ip.is_unspecified:
                raise CompanionError(f"{host} isn't a private home-network address; the companion only listens on your own network")
            try:
                cert, key, fp = tls.ensure(host)
                ctx = tls.server_context(cert, key)
            except (tls.CertError, OSError, ssl.SSLError) as e:
                raise CompanionError(f"couldn't set up HTTPS, so the companion stays off: {e}") from None
            try:
                srv = _Server((host, int(self.cfg.get("remote.port", DEFAULT_PORT))), _handler(self))
            except OSError as e:
                raise CompanionError(f"couldn't listen on {host}: {e.strerror or e}") from None
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
            self._srv, self.host, self.port, self.fp = srv, host, srv.server_address[1], fp
            threading.Thread(target=srv.serve_forever, name="pacman-companion", daemon=True).start()
        self.app.audit.log("companion_started", host=host, port=self.port, fingerprint=fp)
        return self.state()

    def stop(self) -> None:
        with self._lock:
            srv, self._srv = self._srv, None
        if srv:
            srv.shutdown()
            srv.server_close()
            self.sessions.drop_all()
            self.pairing.cancel()
            self.approvals.deny_all(None, "companion stopped")
            self.app.audit.log("companion_stopped")

    def new_pair_code(self) -> dict:
        if not self._srv:
            raise CompanionError("turn the phone companion on first")
        code = self.pairing.new()
        self.app.audit.log("companion_pair_code")
        from ...util_qr import QRError, matrix, rows
        link = f"{self.url().rstrip('/')}/#pair={code}&fp={(self.fp or '').replace(':', '')[:16]}"
        try:
            qr = rows(matrix(link, "M"))                 # the code rides in the #fragment: browsers never send it to any server
        except QRError:
            qr = []
        return {"code": code, "url": self.url(), "fingerprint": self.fp, "minutes": 5, "qr": qr, "link": link}

    def renew_certificate(self) -> dict:
        was = self.running()
        self.stop()
        tls.ensure(str(self.cfg.get("remote.bind", "") or "") or lan_ip() or "127.0.0.1", renew=True)
        self.app.audit.log("companion_cert_renewed")
        return self.start() if was else self.state()

    def state(self) -> dict:
        return {"enabled": bool(self.cfg.get("remote.enabled", False)), "running": self.running(), "url": self.url(),
                "fingerprint": self.fp, "pairing_open": self.pairing.open(), "devices": self.devices(),
                "allow_high": bool(self.cfg.get("phone.allow_high", False))}

    # ---------------------------------------------------------- what a paired phone can ask for
    def status_for(self, device: str, since: float = 0.0) -> dict:
        a = self.app
        st = a.status_dict()
        mine = [{"id": k, "text": r["text"], "status": r["status"], "answer": r["answer"], "ts": r["ts"]}
                for k, r in self.requests.items() if r["device"] == device][-5:]
        tasks = [{"id": t.id, "title": short(redact(t.title), 80), "status": t.status, "secs": round(t.elapsed, 1)} for t in a.board.recent(8)]
        return {"version": st.get("version"), "estop": bool(a.guardian.estopped), "tasks": tasks, "requests": mine,
                "approvals": self.approvals.pending(device) + self.pc_approvals(),
                "notes": [n for n in self.notes if n["ts"] > since][-15:], "server_time": int(self.clock()),
                "device": (self.store.get(device) or {}).get("name", "")}

    def pc_approvals(self) -> list[dict]:
        """Approvals waiting at the PC that the phone is allowed to answer (never admin/shell/secret, never HIGH unless allowed)."""
        ttl = float(self.cfg.get("security.approval_timeout", 120))
        out = []
        for r in self.app.broker.pending():
            if can_approve_remotely(r.tool, r.level, self.cfg)[0]:
                out.append({"id": f"pc-{r.id}", "tool": r.tool, "summary": short(redact(r.summary), 300), "reason": short(redact(r.reason), 200),
                            "level": r.level, "digest": args_digest(r.tool, r.args), "expires_in": max(0, int(r.created + ttl - self.clock())),
                            "from_pc": True})
        return out

    def approve(self, device: str, rid: str, approve: bool, digest: str) -> tuple[bool, str]:
        rid = str(rid or "")
        if not rid.startswith("pc-"):
            return self.approvals.resolve(device, rid, approve, digest, via="lan" if device.startswith("lan-") else "telegram")
        try:
            num = int(rid[3:])
        except ValueError:
            return False, "no such approval"
        req = next((r for r in self.app.broker.pending() if r.id == num), None)
        if req is None:
            return False, "no such approval waiting"
        ok, why = can_approve_remotely(req.tool, req.level, self.cfg)
        if not ok:
            return False, why
        if digest != args_digest(req.tool, req.args):
            return False, "that approval was for a different action"
        if self.clock() > req.created + float(self.cfg.get("security.approval_timeout", 120)):
            return False, "that approval expired"
        done = self.app.broker.resolve(num, bool(approve), remember=False)
        self.app.audit.log("companion_pc_approval", device=device, id=num, tool=req.tool, approved=bool(approve), ok=done)
        return (done, "approved" if approve else "denied") if done else (False, "already answered")

    def ask(self, device: str, text: str) -> str:
        text = str(text or "").strip()
        if not text:
            raise CompanionError("say something")
        if len(text) > 2000:
            raise CompanionError("that's too long (2000 characters at most)")
        if self.app.guardian.estopped:
            raise CompanionError("Emergency Stop is on. Resume at the PC.")
        if not self.ask_rate.allow(device):
            raise CompanionError("slow down a little")
        with self._lock:
            if device in self._busy:
                raise CompanionError("still working on your last request")
            self._busy.add(device)
        rid = secrets.token_urlsafe(9)
        self.requests[rid] = {"device": device, "text": short(redact(text), 200), "status": "running", "answer": "", "ts": round(self.clock(), 1)}
        while len(self.requests) > 50:
            self.requests.pop(next(iter(self.requests)))
        self.app.audit.log("companion_ask", device=device, id=rid, chars=len(text))
        approver = RemoteApprover(self.approvals, device, float(self.cfg.get("remote.approval_ttl", 120)))
        threading.Thread(target=self._run, args=(rid, device, text, approver), name="pacman-companion-ask", daemon=True).start()
        return rid

    def _run(self, rid: str, device: str, text: str, approver) -> None:
        r = self.requests.get(rid, {})
        try:
            res = self.app.ask(text, approver=approver, source="phone")
            r.update(status="done", answer=short(redact(res.answer or "(done)"), 3500))
        except Exception as e:  # noqa: BLE001
            r.update(status="failed", answer=short(redact(f"Something went wrong: {e}"), 300))
        finally:
            self._busy.discard(device)


# ---------------------------------------------------------------- HTTP
def _handler(c: RemoteCompanion):
    class H(BaseHTTPRequestHandler):
        server_version, sys_version = "Pakman", ""
        protocol_version = "HTTP/1.1"
        timeout = 15

        def setup(self):
            if not private_peer(self.client_address[0]):               # only your own network: drop before any TLS work
                raise ConnectionAbortedError("not a private address")
            self.request.settimeout(self.timeout)
            self.request.do_handshake()                                 # in this worker thread, so a slow client can't block others
            super().setup()

        def handle(self):
            try:
                super().handle()
            except (ssl.SSLError, ConnectionError, TimeoutError, socket.timeout):
                pass

        def log_message(self, *a):
            pass

        # ---- helpers
        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj, default=str).encode("utf-8"))

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") == f"{c.host}:{c.port}"

        def _ip(self) -> str:
            return self.client_address[0]

        def _body(self) -> bytes | None:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if n < 0 or n > MAX_BODY:
                return None
            return self.rfile.read(n) if n else b""

        def _authed(self, body: bytes) -> str | None:
            ip = self._ip()
            try:
                device = c.sessions.verify(self.command, self.path, self.headers, body)
            except AuthError as e:
                c.lockout.fail(ip)
                c.app.audit.log("companion_auth_fail", ip=ip, reason=str(e), path=urlparse(self.path).path[:40])
                self._json(401, {"error": "unauthorized"})
                return None
            if not c.store.active(device):
                c.sessions.drop_device(device)
                self._json(401, {"error": "unauthorized"})
                return None
            if not c.rate.allow(device):
                self._json(429, {"error": "too many requests"})
                return None
            c.lockout.ok(ip)
            c.store.touch(device)
            return device

        # ---- routes
        def do_GET(self):
            if not self._host_ok():
                return self._json(421, {"error": "wrong host"})
            if c.lockout.locked(self._ip()):
                return self._json(429, {"error": "locked; try again later"})
            u = urlparse(self.path)
            if u.path in STATIC and not u.query:
                name, ctype = STATIC[u.path]
                try:
                    return self._send(200, (UI / name).read_bytes(), ctype)
                except OSError:
                    return self._json(404, {"error": "not found"})
            if not u.path.startswith("/api/"):
                return self._json(404, {"error": "not found"})
            device = self._authed(b"")
            if device is None:
                return
            q = parse_qs(u.query)
            if u.path == "/api/status":
                try:
                    since = float((q.get("since") or ["0"])[0])
                except ValueError:
                    since = 0.0
                return self._json(200, c.status_for(device, since))
            if u.path == "/api/request":
                r = c.requests.get((q.get("id") or [""])[0])
                if not r or r["device"] != device:
                    return self._json(404, {"error": "no such request"})
                return self._json(200, {k: r[k] for k in ("status", "answer", "text")})
            return self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._host_ok():
                return self._json(421, {"error": "wrong host"})
            ip = self._ip()
            if c.lockout.locked(ip):
                return self._json(429, {"error": "locked; try again later"})
            if not c.rate.allow("ip:" + ip):
                return self._json(429, {"error": "too many requests"})
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                return self._json(415, {"error": "JSON only"})               # also forces a CORS preflight, which we never grant
            body = self._body()
            if body is None:
                return self._json(413, {"error": "too large"})
            try:
                data = json.loads(body or b"{}")
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                return self._json(400, {"error": "bad JSON"})
            path = urlparse(self.path).path
            if path == "/api/pair":
                ok, msg = c.pairing.redeem(str(data.get("code") or ""))
                if not ok:
                    c.lockout.fail(ip)
                    c.app.audit.log("companion_pair_fail", ip=ip, reason=msg)
                    return self._json(401, {"error": msg})
                device, secret = c.store.add_lan(clean_name(data.get("name")) or "Phone")
                c.app.audit.log("companion_paired", device=device, ip=ip, name=clean_name(data.get("name")))
                c.app.bus.publish("notify", title="Phone paired", message=f"{clean_name(data.get('name')) or 'A phone'} can now reach Pakman on your Wi-Fi")
                return self._json(200, {"device": device, "secret": secret, "fingerprint": c.fp})
            if path == "/api/session":
                device = str(data.get("device") or "")
                if not c.store.check_secret(device, str(data.get("secret") or "")):
                    c.lockout.fail(ip)
                    c.app.audit.log("companion_auth_fail", ip=ip, reason="bad device secret", device=device[:48])
                    return self._json(401, {"error": "unauthorized"})
                c.lockout.ok(ip)
                sid, key = c.sessions.open(device)
                c.store.touch(device)
                c.app.audit.log("companion_session", device=device, ip=ip)
                return self._json(200, {"session": sid, "key": key, "server_time": int(c.clock()), "skew": c.sessions.skew})
            device = self._authed(body)
            if device is None:
                return
            try:
                if path == "/api/ask":
                    return self._json(200, {"id": c.ask(device, data.get("text"))})
                if path == "/api/approve":
                    ok, msg = c.approve(device, str(data.get("id") or ""), data.get("approve") is True, str(data.get("digest") or ""))
                    return self._json(200 if ok else 409, {"ok": ok, "message": msg})
                if path == "/api/estop":
                    c.emergency_stop(device)
                    return self._json(200, {"ok": True, "estop": True})
                if path == "/api/unpair":
                    c.revoke(device, why=device)
                    return self._json(200, {"ok": True})
                if path == "/api/panic":
                    c.emergency_stop(device)
                    n = c.revoke_all(why=device)
                    return self._json(200, {"ok": True, "revoked": n})
            except CompanionError as e:
                return self._json(409, {"error": str(e)})
            return self._json(404, {"error": "not found"})

        def do_PUT(self):
            self._json(405, {"error": "method not allowed"})

        do_DELETE = do_PATCH = do_OPTIONS = do_PUT

    return H


"""API framework: a local JSON-lines API over a Unix socket (~/.pacman/pacman.sock, mode 0600). No URL, no TCP port:
only processes running as YOU can connect (SO_PEERCRED is checked). Scripts, hotkey tools, i3 binds, cron jobs,
or other programs can talk to a running PacMan:

    echo '{"method":"ask","params":{"prompt":"what is my cpu usage?"}}' | nc -U ~/.pacman/pacman.sock
    pacman-ai ask "..."        # uses this socket automatically when a PacMan daemon is running
"""
from __future__ import annotations

import json
import os
import socket
import socketserver
import struct
import threading

from .. import paths


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            creds = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _, uid, _ = struct.unpack("3i", creds)
            if uid != os.getuid() and uid != 0:        # (only reached where SO_PEERCRED exists)
                self.wfile.write(b'{"ok": false, "error": "forbidden"}\n')
                return
        except (OSError, AttributeError):
            pass
        for line in self.rfile:
            if not line.strip():
                continue
            req: dict = {}
            try:
                req = json.loads(line)
                fn = self.server.api.methods.get(req.get("method"))
                if fn is None:
                    resp = {"ok": False, "error": f"unknown method '{req.get('method')}'"}
                else:
                    resp = {"ok": True, "result": fn(**(req.get("params") or {}))}
            except Exception as e:  # noqa: BLE001
                resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            if isinstance(req, dict) and "id" in req:
                resp["id"] = req["id"]
            try:
                self.wfile.write((json.dumps(resp, default=str) + "\n").encode())
                self.wfile.flush()
            except OSError:
                return


class _Server(socketserver.ThreadingMixIn, getattr(socketserver, "UnixStreamServer", socketserver.TCPServer)):   # no Unix sockets on Windows (the API is off there)
    daemon_threads = True
    allow_reuse_address = True


class ApiServer:
    def __init__(self, app):
        self.app = app
        self.path = paths.file("pacman.sock")
        self.methods: dict = {}
        self._srv: _Server | None = None
        self._install_defaults()

    def register(self, name: str, fn) -> None:
        self.methods[name] = fn

    def _install_defaults(self) -> None:
        a = self.app
        self.methods.update({
            "ping": lambda: "pong",
            "status": a.status_dict,
            "ask": lambda prompt: _ask(a, prompt),
            "tools": lambda: a.registry.names(),
            "call": lambda tool, args=None: _call(a, tool, args or {}),
            "tasks": lambda: [{"id": t.id, "title": t.title, "status": t.status, "elapsed": round(t.elapsed, 1)} for t in a.board.recent(20)],
            "goals": lambda: a.goals.list("active"),
            "alerts": lambda: a.security.alerts(True, 30),
            "approvals": lambda: [{"id": r.id, "tool": r.tool, "summary": r.summary, "level": r.level, "reason": r.reason} for r in a.broker.pending()],
            "approve": lambda id, approve=True: a.broker.resolve(int(id), bool(approve)),
            "estop": lambda reason="api": a.guardian.emergency_stop(reason),
            "events": lambda n=30: a.bus.recent(int(n)),
        })

    def start(self) -> bool:
        """Returns False if another PacMan process is already serving the socket."""
        if self._srv:
            return True
        if not hasattr(socket, "AF_UNIX"):               # Windows: no Unix sockets; the desktop app talks to PacMan in-process instead
            return False
        try:
            client_call("ping", timeout=1)
            return False
        except (ConnectionError, RuntimeError, OSError, ValueError):
            pass
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        self._srv = _Server(str(self.path), _Handler)
        self._srv.api = self
        os.chmod(self.path, 0o600)
        threading.Thread(target=self._srv.serve_forever, name="api", daemon=True).start()
        return True

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _ask(app, prompt: str) -> dict:
    res = app.ask(prompt, approver=app.broker, source="api")
    return {"answer": res.answer, "ok": res.ok, "steps": res.steps}


def _call(app, tool: str, args: dict) -> dict:
    from .registry import CallContext
    r = app.registry.call(tool, args, CallContext(approver=app.broker, source="api"))
    return {"ok": r.ok, "output": r.output, "denied": r.denied}


def client_call(method: str, params: dict | None = None, timeout: float = 600):
    """Talk to a running PacMan. Raises ConnectionError if none is running."""
    path = paths.file("pacman.sock")
    if not hasattr(socket, "AF_UNIX"):
        raise ConnectionError("no PacMan daemon is running")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
    except OSError as e:
        raise ConnectionError("no PacMan daemon is running") from e
    with s:
        s.sendall((json.dumps({"method": method, "params": params or {}}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    resp = json.loads(buf or b"{}")
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error", "request failed"))
    return resp["result"]

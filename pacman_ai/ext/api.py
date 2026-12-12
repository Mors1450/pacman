"""Local API: talk to the RUNNING Pakman from a terminal, a script, a hotkey tool or a scheduled task.

    pacman-ai ask "what's my cpu usage?"     # uses this automatically when Pakman is running

Transport: a Windows named pipe, \\\\.\\pipe\\pakman-<your user> (no TCP port, nothing on the network). Every connection must pass an
HMAC challenge with a random secret stored in Pakman's data folder (%APPDATA%\\PacMan\\api.key, private to your Windows account),
so other users and sandboxed code can't drive Pakman. Messages are JSON (send_bytes/recv_bytes) - never pickle - and every action
still goes through the Guardian and approvals exactly as if you typed it."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import secrets
import threading
from multiprocessing.connection import Client, Listener

from .. import paths

FAMILY = "AF_PIPE"                         # Windows named pipe (tests/posix_harness.py swaps this in a developer container)


def address() -> str:
    """One pipe per Windows user AND Pakman data folder, so a second data folder (or a test) never collides with the real one."""
    ident = getpass.getuser().lower() + "|" + os.path.normcase(str(paths.home()))
    who = hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12]
    return rf"\\.\pipe\pakman-{who}"


def _key(create: bool) -> bytes | None:
    f = paths.file("api.key")
    if f.exists():
        k = f.read_bytes()
        if len(k) >= 32:
            return k
    if not create:
        return None
    k = secrets.token_bytes(32)
    f.write_bytes(k)
    return k


class ApiServer:
    def __init__(self, app):
        self.app = app
        self.methods: dict = {}
        self._listener: Listener | None = None
        self._stop = threading.Event()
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
            "approve": lambda id, approve=True, remember=False: a.broker.resolve(int(id), bool(approve), bool(remember)),
            "estop": lambda reason="api": a.guardian.emergency_stop(reason),
            "events": lambda n=30: a.bus.recent(int(n)),
        })

    def dispatch(self, raw: bytes) -> bytes:
        """One JSON request -> one JSON response (pure: tested without a pipe)."""
        req: dict = {}
        try:
            req = json.loads(raw.decode("utf-8"))
            fn = self.methods.get(req.get("method"))
            if fn is None:
                resp = {"ok": False, "error": f"unknown method '{req.get('method')}'"}
            else:
                resp = {"ok": True, "result": fn(**(req.get("params") or {}))}
        except Exception as e:  # noqa: BLE001
            resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        if isinstance(req, dict) and "id" in req:
            resp["id"] = req["id"]
        return json.dumps(resp, default=str).encode("utf-8")

    def start(self) -> bool:
        """Returns False if another Pakman process is already serving the pipe."""
        if self._listener:
            return True
        try:
            client_call("ping", timeout=1)
            return False
        except (ConnectionError, RuntimeError, OSError, ValueError):
            pass
        try:
            self._listener = Listener(address(), family=FAMILY, authkey=_key(create=True))
        except OSError:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._serve, name="api", daemon=True)
        self._thread.start()
        return True

    def _serve(self) -> None:
        while not self._stop.is_set() and self._listener is not None:
            try:
                conn = self._listener.accept()              # the HMAC challenge happens here; wrong key -> AuthenticationError
            except Exception:  # noqa: BLE001 - a bad client must never stop the server
                if self._stop.is_set():
                    return
                continue
            if self._stop.is_set():                         # the wake-up connection from stop()
                conn.close()
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn) -> None:
        with conn:
            while not self._stop.is_set():
                try:
                    raw = conn.recv_bytes(maxlength=1_000_000)
                except (EOFError, OSError):
                    return
                try:
                    conn.send_bytes(self.dispatch(raw))
                except OSError:
                    return

    def stop(self) -> None:
        """Stop serving and release the pipe name. accept() blocks inside Windows on the pipe instance it is waiting on and
        close() can't reach that handle, so stop() connects once to wake it, lets the thread exit, then closes the rest."""
        self._stop.set()
        lst = self._listener
        if lst is None:
            return
        thread = getattr(self, "_thread", None)
        if thread is not None and thread.is_alive():
            def wake():
                try:
                    Client(address(), family=FAMILY, authkey=_key(create=False) or b"").close()
                except Exception:  # noqa: BLE001 - the server may already be gone
                    pass
            threading.Thread(target=wake, daemon=True).start()
            thread.join(3)
        self._listener = None
        try:
            lst.close()
        except OSError:
            pass


def _ask(app, prompt: str) -> dict:
    res = app.ask(prompt, approver=app.broker, source="api")
    return {"answer": res.answer, "ok": res.ok, "steps": res.steps}


def _call(app, tool: str, args: dict) -> dict:
    from .registry import CallContext
    r = app.registry.call(tool, args, CallContext(approver=app.broker, source="api"))
    return {"ok": r.ok, "output": r.output, "denied": r.denied}


def client_call(method: str, params: dict | None = None, timeout: float = 600):
    """Talk to a running Pakman. Raises ConnectionError if none is running (or the key doesn't match)."""
    key = _key(create=False)
    if key is None:
        raise ConnectionError("no Pakman is running")
    box: dict = {}

    def work():
        try:
            with Client(address(), family=FAMILY, authkey=key) as c:
                c.send_bytes(json.dumps({"method": method, "params": params or {}}).encode("utf-8"))
                box["raw"] = c.recv_bytes()
        except Exception as e:  # noqa: BLE001
            box["err"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise ConnectionError("Pakman didn't answer in time")
    if "err" in box:
        raise ConnectionError("no Pakman is running") from box["err"]
    resp = json.loads(box["raw"] or b"{}")
    if not resp.get("ok"):
        raise RuntimeError(resp.get("error", "request failed"))
    return resp["result"]

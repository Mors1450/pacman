"""Connector framework: the shared plumbing every connector uses.

  * Http          - stdlib HTTPS client pinned to the connector's own hosts (the token is never sent anywhere else, redirects are never
                    followed), a token-bucket rate limiter, bounded retries with exponential backoff + jitter for SAFE requests only
                    (GET/HEAD; a POST that sends an email or creates an issue is never repeated automatically), Retry-After honoured,
                    ETag caching, a response size cap, and one audit entry per request (method, host, path - never query strings,
                    bodies or tokens).
  * Scope         - a named permission a connector can use. Read scopes are granted by default; write scopes must be granted
                    explicitly (and every write still asks through the Guardian).
  * Connector     - base class: configured / health / disconnect (revoke) / scope checks.
  * ConnectorManager - discovery, per-connector enable/disable and scope grants (in config), status, and the action history
                    (SQLite table `connector_log`, redacted).
"""
from __future__ import annotations

import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from ...util import redact, register_secret, short

UA = "Pakman-Connector/1.0 (Windows)"
SAFE_METHODS = ("GET", "HEAD")
RETRY_STATUS = (429, 500, 502, 503, 504)
MAX_BODY = 5_000_000


class ConnectorError(RuntimeError):
    """kind: needs_setup | locked | auth | denied | rate_limited | http | network | invalid"""

    def __init__(self, message: str, kind: str = "http", status: int = 0, retry_after: float = 0.0):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


@dataclass(frozen=True)
class Scope:
    name: str
    description: str
    write: bool = False
    provider: str = ""            # the provider's own scope string (OAuth), if any


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes
    not_modified: bool = False

    def json(self):
        if not self.body:
            return {}
        try:
            return json.loads(self.body.decode("utf-8", "replace"))
        except ValueError as e:
            raise ConnectorError("the service sent something that isn't JSON", "http", self.status) from e

    def header(self, name: str, default: str = "") -> str:
        low = name.lower()
        for k, v in self.headers.items():
            if k.lower() == low:
                return v
        return default


class RateLimiter:
    """Token bucket: `per_minute` requests a minute with a small burst. acquire() waits briefly or refuses (never hammers a service)."""

    def __init__(self, per_minute: float = 60, burst: int = 10, clock=time.monotonic, sleep=time.sleep):
        self.rate, self.burst = per_minute / 60.0, max(1, burst)
        self.tokens, self.clock, self.sleep = float(self.burst), clock, sleep
        self.last = clock()
        self.blocked_until = 0.0              # set when the service itself says "slow down"
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
        self.last = now

    def block(self, seconds: float) -> None:
        with self._lock:
            self.blocked_until = max(self.blocked_until, self.clock() + max(0.0, seconds))

    def acquire(self, max_wait: float = 10.0) -> None:
        with self._lock:
            now = self.clock()
            if self.blocked_until > now:
                wait = self.blocked_until - now
                if wait > max_wait:
                    raise ConnectorError(f"rate limited by the service; try again in {int(wait) + 1} s", "rate_limited", retry_after=wait)
                self.sleep(wait)
            self._refill()
            if self.tokens < 1:
                wait = (1 - self.tokens) / self.rate
                if wait > max_wait:
                    raise ConnectorError(f"Pakman's own rate limit for this service; try again in {int(wait) + 1} s", "rate_limited", retry_after=wait)
                self.sleep(wait)
                self._refill()
            self.tokens -= 1


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, dict, bytes]:
    """The real network path (stdlib urllib, system certificate store, no redirects)."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read(MAX_BODY + 1)
    except urllib.error.HTTPError as e:
        try:
            data = e.read(200_000)
        except Exception:  # noqa: BLE001
            data = b""
        return e.code, dict(e.headers or {}), data
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise ConnectorError(f"couldn't reach {urllib.parse.urlparse(url).hostname}: {type(e).__name__}", "network") from None


class Http:
    def __init__(self, connector_id: str, allowed_hosts: tuple[str, ...], *, audit=None, limiter: RateLimiter | None = None,
                 transport=None, sleep=time.sleep, max_retries: int = 3, timeout: float = 20, allow_http_loopback: bool = False,
                 cancelled=None):
        self.cid, self.allowed = connector_id, tuple(h.lower() for h in allowed_hosts)
        self.audit, self.limiter = audit, limiter or RateLimiter()
        self.transport, self.sleep = transport or urllib_transport, sleep
        self.max_retries, self.timeout, self.allow_http_loopback = max_retries, timeout, allow_http_loopback
        self.cancelled = cancelled or (lambda: False)
        self._etags: dict[str, tuple[str, bytes]] = {}
        self.last_status = 0
        self.rate_remaining: int | None = None

    def check_url(self, url: str) -> urllib.parse.ParseResult:
        p = urllib.parse.urlparse(url)
        host = (p.hostname or "").lower()
        loop = host in ("127.0.0.1", "localhost", "::1")
        if p.scheme != "https" and not (p.scheme == "http" and loop and self.allow_http_loopback):
            raise ConnectorError(f"{self.cid}: only https:// URLs are allowed", "invalid")
        if host not in self.allowed:
            raise ConnectorError(f"{self.cid}: refusing to send credentials to {host or 'an unknown host'}", "invalid")
        return p

    def request(self, method: str, url: str, *, headers: dict | None = None, params: dict | None = None, json_body=None,
                data: bytes | None = None, etag: bool = False, retry: bool | None = None, ok=(200, 201, 202, 204)) -> Response:
        method = method.upper()
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
        p = self.check_url(url)
        hdrs = {"User-Agent": UA, "Accept": "application/json", **(headers or {})}
        body = data
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        cached = self._etags.get(url) if etag and method == "GET" else None
        if cached:
            hdrs["If-None-Match"] = cached[0]
        may_retry = (method in SAFE_METHODS) if retry is None else retry
        attempt = 0
        while True:
            if self.cancelled():
                raise ConnectorError("cancelled (emergency stop)", "denied")
            self.limiter.acquire()
            t0 = time.monotonic()
            err: ConnectorError | None = None
            try:
                status, rh, raw = self.transport(method, url, hdrs, body, self.timeout)
            except ConnectorError as e:
                status, rh, raw, err = 0, {}, b"", e
            ms = int((time.monotonic() - t0) * 1000)
            self.last_status = status
            self._audit(method, p, status, ms, attempt, err)
            resp = Response(status, rh or {}, raw[:MAX_BODY])
            rem = resp.header("X-RateLimit-Remaining")
            if rem.isdigit():
                self.rate_remaining = int(rem)
            retry_after = _retry_after(resp)
            if status == 429 or (status == 403 and rem == "0"):
                self.limiter.block(retry_after or 60)
            transient = err is not None or status in RETRY_STATUS
            if transient and may_retry and attempt < self.max_retries:
                delay = min(60.0, retry_after or (0.5 * (2 ** attempt))) + random.uniform(0, 0.25)
                attempt += 1
                self.sleep(delay)
                continue
            if err is not None:
                raise err
            if status == 304 and cached:
                return Response(200, resp.headers, cached[1], not_modified=True)
            if status in ok:
                if etag and method == "GET" and resp.header("ETag"):
                    self._etags[url] = (resp.header("ETag"), resp.body)
                    if len(self._etags) > 200:
                        self._etags.pop(next(iter(self._etags)))
                return resp
            raise _http_error(self.cid, resp, retry_after)

    def _audit(self, method, p, status, ms, attempt, err) -> None:
        if self.audit is None:
            return
        try:
            self.audit.log("connector_http", connector=self.cid, method=method, host=p.hostname, path=short(p.path, 120),
                           status=status, ms=ms, attempt=attempt, error=(err.kind if err else ""))
        except Exception:  # noqa: BLE001 - auditing must never break the call
            pass


def _retry_after(resp: Response) -> float:
    v = resp.header("Retry-After")
    try:
        return max(0.0, min(3600.0, float(v)))
    except ValueError:
        pass
    reset = resp.header("X-RateLimit-Reset")
    if reset.isdigit() and resp.header("X-RateLimit-Remaining") == "0":
        return max(0.0, min(3600.0, int(reset) - time.time()))
    return 0.0


def _http_error(cid: str, resp: Response, retry_after: float) -> ConnectorError:
    try:
        d = resp.json()
    except ConnectorError:
        d = None
    msg = ""
    if isinstance(d, dict):
        e = d.get("error")
        if isinstance(e, dict):
            msg = e.get("message", "")
        elif isinstance(e, str):
            msg = d.get("error_description") or e
        else:
            msg = d.get("message", "")
    msg = short(redact(str(msg or "")), 200)
    s = resp.status
    if s in (401,):
        return ConnectorError(f"{cid}: the service rejected the credentials (401). Reconnect it. {msg}".strip(), "auth", s)
    if s == 403 and resp.header("X-RateLimit-Remaining") == "0":
        return ConnectorError(f"{cid}: rate limit reached; try again later", "rate_limited", s, retry_after)
    if s == 403:
        return ConnectorError(f"{cid}: permission denied by the service (403) - the token/app may lack this permission. {msg}".strip(), "denied", s)
    if s == 404:
        return ConnectorError(f"{cid}: not found (404) - wrong name, or the token can't see it. {msg}".strip(), "http", s)
    if s == 429:
        return ConnectorError(f"{cid}: rate limited (429); try again in {int(retry_after or 60)} s", "rate_limited", s, retry_after)
    if 300 <= s < 400:
        return ConnectorError(f"{cid}: the service redirected; Pakman doesn't follow redirects with your credentials", "http", s)
    return ConnectorError(f"{cid}: HTTP {s} {msg}".strip(), "http", s)


# ====================================================================== connectors

class Connector:
    id = ""
    title = ""
    kind = ""                                    # dev | calendar | mail | storage | home
    scopes: tuple[Scope, ...] = ()
    hosts: tuple[str, ...] = ()
    setup_help = ""
    vault_keys: tuple[str, ...] = ()
    default_grants: tuple[str, ...] | None = None     # None = every read scope (least privilege); writes always need a grant

    def __init__(self, manager: "ConnectorManager"):
        self.m = manager
        self.cfg, self.vault, self.audit = manager.cfg, manager.vault, manager.audit
        self.http = Http(self.id, self.hosts, audit=self.audit, limiter=RateLimiter(*self.rate_limit()),
                         transport=manager.transport, sleep=manager.sleep, cancelled=manager.cancelled)

    # ---- override
    def rate_limit(self) -> tuple[float, int]:
        return 60, 10

    def configured(self) -> bool:
        return False

    def check(self) -> str:
        """One cheap real call proving the credentials work. Returns a short identity string."""
        raise NotImplementedError

    def on_scope_change(self, scope: str, granted: bool) -> None:
        """Hook: keep a connector's own settings in step with a grant/revoke."""

    def revoke_remote(self) -> str:
        """Revoke at the provider when the provider offers it. Returns what happened (honestly)."""
        return ""

    # ---- shared
    def secret(self, key: str) -> str:
        if self.vault is None or self.vault.locked:
            raise ConnectorError(f"{self.title}: the vault is locked - unlock it so I can use the stored credentials", "locked")
        val = self.vault.get(key) or ""
        if val:
            register_secret(val)
        return val

    def setting(self, key: str, default=None):
        return self.cfg.get(f"connectors.{self.id}.{key}", default)

    def granted(self) -> set[str]:
        return self.m.granted(self.id)

    def require(self, scope: str) -> None:
        self.m.require(self.id, scope)

    def scope(self, name: str) -> Scope:
        for s in self.scopes:
            if s.name == name:
                return s
        raise ConnectorError(f"{self.id} has no scope '{name}'", "invalid")


class ConnectorManager:
    def __init__(self, cfg, vault, db, audit=None, *, transport=None, sleep=time.sleep, cancelled=None, bus=None):
        self.cfg, self.vault, self.db, self.audit, self.bus = cfg, vault, db, audit, bus
        self.transport, self.sleep, self.cancelled = transport, sleep, cancelled or (lambda: False)
        self.connectors: dict[str, Connector] = {}
        self._health: dict[str, dict] = {}
        db.script("""CREATE TABLE IF NOT EXISTS connector_log(id INTEGER PRIMARY KEY, ts REAL, connector TEXT, action TEXT,
                     target TEXT, ok INTEGER, detail TEXT);
                     CREATE INDEX IF NOT EXISTS connector_log_ts ON connector_log(ts);""")

    def add(self, cls) -> Connector:
        c = cls(self)
        self.connectors[c.id] = c
        return c

    def get(self, cid: str) -> Connector:
        c = self.connectors.get((cid or "").strip().lower())
        if c is None:
            raise ConnectorError(f"no connector called '{cid}'. Available: {', '.join(self.connectors)}", "invalid")
        return c

    # ---- permissions
    def enabled(self, cid: str) -> bool:
        return bool(self.cfg.get(f"connectors.{cid}.enabled", True))

    def set_enabled(self, cid: str, on: bool) -> str:
        c = self.get(cid)
        self.cfg.set(f"connectors.{c.id}.enabled", bool(on))
        self.record(c.id, "enable" if on else "disable", "", True)
        return f"{c.title} {'enabled' if on else 'disabled - every call is refused until you enable it again'}."

    def granted(self, cid: str) -> set[str]:
        c = self.connectors[cid]
        stored = self.cfg.get(f"connectors.{cid}.granted", None)
        if stored is None:
            if c.default_grants is not None:
                return set(c.default_grants)
            return {s.name for s in c.scopes if not s.write}           # least privilege: read-only until you grant more
        valid = {s.name for s in c.scopes}
        return {s for s in stored if s in valid}

    def grant(self, cid: str, scope: str) -> str:
        c = self.get(cid)
        s = c.scope(scope)
        g = self.granted(c.id) | {s.name}
        self.cfg.set(f"connectors.{c.id}.granted", sorted(g))
        c.on_scope_change(s.name, True)
        self.record(c.id, "grant", s.name, True)
        extra = " Each use still asks you first." if s.write else ""
        oauth = " This needs a fresh sign-in so the service grants it too: run connector.connect again." if s.provider else ""
        return f"Granted {c.title} '{s.name}' ({s.description}).{extra}{oauth}"

    def revoke(self, cid: str, scope: str) -> str:
        c = self.get(cid)
        s = c.scope(scope)
        g = self.granted(c.id) - {s.name}
        self.cfg.set(f"connectors.{c.id}.granted", sorted(g))
        c.on_scope_change(s.name, False)
        self.record(c.id, "revoke", s.name, True)
        return f"Revoked {c.title} '{s.name}'. It is refused from now on."

    def require(self, cid: str, scope: str) -> None:
        c = self.connectors[cid]
        if not self.enabled(cid):
            raise ConnectorError(f"{c.title} is disabled (connector.enable {cid} to turn it back on)", "denied")
        if self.cancelled():
            raise ConnectorError("emergency stop is active", "denied")
        if scope not in self.granted(cid):
            s = c.scope(scope)
            raise ConnectorError(f"{c.title} doesn't have the '{scope}' permission ({s.description}). "
                                 f"Grant it with: connector.grant {cid} {scope}", "denied")

    # ---- status / health
    def status(self) -> list[dict]:
        out = []
        for c in self.connectors.values():
            g = self.granted(c.id)
            try:
                conf = c.configured()
            except Exception:  # noqa: BLE001
                conf = False
            h = self._health.get(c.id, {})
            if not self.enabled(c.id):
                state = "disabled"
            elif not conf:
                state = "needs setup"
            else:
                state = h.get("state", "not checked")
            last = self.db.one("SELECT ts FROM connector_log WHERE connector=? ORDER BY id DESC LIMIT 1", (c.id,))
            out.append({"id": c.id, "title": c.title, "kind": c.kind, "configured": conf, "enabled": self.enabled(c.id), "state": state,
                        "detail": h.get("detail", ""), "checked": h.get("ts"), "last_used": last["ts"] if last else None,
                        "can_read": [s.name for s in c.scopes if not s.write and s.name in g],
                        "can_change": [s.name for s in c.scopes if s.write and s.name in g],
                        "not_granted": [s.name for s in c.scopes if s.name not in g], "setup": c.setup_help})
        return out

    def health(self, cid: str = "") -> list[dict]:
        out = []
        for c in ([self.get(cid)] if cid else list(self.connectors.values())):
            ts = time.time()
            if not self.enabled(c.id):
                h = {"state": "disabled", "detail": "turned off by you"}
            elif not c.configured():
                h = {"state": "needs setup", "detail": c.setup_help}
            else:
                try:
                    h = {"state": "ok", "detail": c.check()}
                except ConnectorError as e:
                    h = {"state": {"locked": "vault locked", "auth": "sign-in expired", "rate_limited": "rate limited",
                                   "network": "unreachable", "denied": "permission denied"}.get(e.kind, "error"), "detail": str(e)}
                except Exception as e:  # noqa: BLE001
                    h = {"state": "error", "detail": f"{type(e).__name__}: {short(redact(str(e)), 160)}"}
            h.update(id=c.id, title=c.title, ts=ts)
            self._health[c.id] = h
            out.append(h)
        return out

    def disconnect(self, cid: str) -> str:
        c = self.get(cid)
        notes = []
        try:
            r = c.revoke_remote()
            if r:
                notes.append(r)
        except Exception as e:  # noqa: BLE001
            notes.append(f"couldn't revoke at the provider ({short(redact(str(e)), 120)})")
        removed = []
        if self.vault is not None and not self.vault.locked:
            for k in c.vault_keys:
                if self.vault.get(k) is not None:
                    self.vault.delete(k)
                    removed.append(k)
        elif c.vault_keys:
            notes.append("the vault is locked, so the stored credentials could NOT be deleted - unlock it and disconnect again")
        self._health.pop(c.id, None)
        self.record(c.id, "disconnect", ",".join(removed), not (c.vault_keys and self.vault is not None and self.vault.locked))
        return f"{c.title}: removed {', '.join(removed) or 'no stored credentials'} from the vault." + (" " + " ".join(notes) if notes else "")

    # ---- history
    def record(self, cid: str, action: str, target: str, ok: bool, detail: str = "") -> None:
        self.db.run("INSERT INTO connector_log(ts,connector,action,target,ok,detail) VALUES(?,?,?,?,?,?)",
                    (time.time(), cid, action[:60], short(redact(str(target)), 160), int(bool(ok)), short(redact(str(detail)), 300)))
        self.db.run("DELETE FROM connector_log WHERE id NOT IN (SELECT id FROM connector_log ORDER BY id DESC LIMIT 5000)")
        if self.audit is not None:
            try:
                self.audit.log("connector_action", connector=cid, action=action[:60], target=short(str(target), 120), ok=bool(ok))
            except Exception:  # noqa: BLE001
                pass
        if self.bus is not None:
            self.bus.publish("connector", connector=cid, action=action[:60], ok=bool(ok))

    def history(self, cid: str = "", n: int = 30) -> list[dict]:
        if cid:
            return self.db.query("SELECT * FROM connector_log WHERE connector=? ORDER BY id DESC LIMIT ?", (cid, int(n)))
        return self.db.query("SELECT * FROM connector_log ORDER BY id DESC LIMIT ?", (int(n),))

    def run(self, cid: str, action: str, target: str, fn):
        """Run one connector action and record the outcome (success or the error) in the history."""
        try:
            out = fn()
        except Exception as e:
            self.record(cid, action, target, False, str(e))
            raise
        self.record(cid, action, target, True)
        return out


@dataclass
class TokenSet:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0
    scope: str = ""
    extra: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps({"access_token": self.access_token, "refresh_token": self.refresh_token, "expires_at": self.expires_at,
                           "scope": self.scope, **({"extra": self.extra} if self.extra else {})})

    @classmethod
    def from_json(cls, raw: str) -> "TokenSet":
        d = json.loads(raw)
        return cls(d.get("access_token", ""), d.get("refresh_token", ""), float(d.get("expires_at", 0)), d.get("scope", ""), d.get("extra") or {})

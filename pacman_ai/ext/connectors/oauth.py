"""OAuth 2.0 for desktop apps, stdlib only.

  * DeviceFlow   - RFC 8628 device authorization grant (Microsoft identity platform). Pakman shows a short code and a Microsoft URL;
                   you sign in in your own browser; Pakman polls the token endpoint (honouring `interval` and `slow_down`).
  * LoopbackFlow - authorization code + PKCE (RFC 7636) with a one-shot listener on http://127.0.0.1:<random port> (RFC 8252).
                   This is Google's documented flow for installed/desktop apps; Google's device flow does NOT allow Calendar or
                   Gmail scopes, which is why Google uses this one.
  * TokenStore   - tokens live only in the encrypted Vault (one JSON entry per connector), refreshed automatically shortly before
                   they expire. Config only ever holds the public client ID.

Nothing here opens a browser by itself: the caller passes an `open_url` function (Pakman's normal browser opener)."""
from __future__ import annotations

import base64
import hashlib
import html
import http.server
import secrets
import threading
import time
import urllib.parse

from ...util import register_secret
from .base import ConnectorError, Http, TokenSet

GRANT_DEVICE = "urn:ietf:params:oauth:grant-type:device_code"


def _form(d: dict) -> bytes:
    return urllib.parse.urlencode({k: v for k, v in d.items() if v not in (None, "")}).encode()


FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def token_from(resp: dict, old_refresh: str = "", now: float | None = None) -> TokenSet:
    at = resp.get("access_token") or ""
    if not at:
        raise ConnectorError("the sign-in service returned no access token", "auth")
    register_secret(at)
    rt = resp.get("refresh_token") or old_refresh
    register_secret(rt)
    exp = (now or time.time()) + float(resp.get("expires_in") or 3600)
    return TokenSet(at, rt, exp, resp.get("scope", ""))


class DeviceFlow:
    def __init__(self, http: Http, device_url: str, token_url: str, client_id: str, scope: str, client_secret: str = "",
                 sleep=time.sleep, clock=time.time):
        self.http, self.device_url, self.token_url = http, device_url, token_url
        self.client_id, self.scope, self.client_secret = client_id, scope, client_secret
        self.sleep, self.clock = sleep, clock

    def start(self) -> dict:
        r = self.http.request("POST", self.device_url, headers=FORM, data=_form({"client_id": self.client_id, "scope": self.scope}),
                              retry=False, ok=(200, 400)).json()
        if r.get("error"):
            raise ConnectorError(f"sign-in couldn't start: {r.get('error_description') or r['error']}"[:300], "auth")
        for k in ("device_code", "user_code", "verification_uri"):
            if not r.get(k):
                raise ConnectorError(f"sign-in service response is missing '{k}'", "auth")
        return {"device_code": r["device_code"], "user_code": r["user_code"], "verification_uri": r["verification_uri"],
                "interval": int(r.get("interval") or 5), "expires_in": int(r.get("expires_in") or 900)}

    def poll(self, start: dict, stop=None) -> TokenSet:
        interval, deadline = max(1, int(start["interval"])), self.clock() + int(start["expires_in"])
        while self.clock() < deadline:
            if stop is not None and stop.is_set():
                raise ConnectorError("sign-in cancelled", "auth")
            self.sleep(interval)
            r = self.http.request("POST", self.token_url, headers=FORM, retry=False, ok=(200, 400, 401),
                                  data=_form({"grant_type": GRANT_DEVICE, "client_id": self.client_id, "device_code": start["device_code"],
                                              "client_secret": self.client_secret})).json()
            err = r.get("error")
            if not err:
                return token_from(r, now=self.clock())
            if err == "authorization_pending":
                continue
            if err == "slow_down":
                interval += 5
                continue
            if err in ("expired_token", "code_expired"):
                raise ConnectorError("the sign-in code expired before you finished; start again", "auth")
            if err in ("access_denied", "authorization_declined"):
                raise ConnectorError("you declined the sign-in", "auth")
            raise ConnectorError(f"sign-in failed: {r.get('error_description') or err}"[:300], "auth")
        raise ConnectorError("the sign-in code expired before you finished; start again", "auth")


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class _Catch(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if "code" in q or "error" in q:
            self.server.result = {k: v[0] for k, v in q.items()}
            msg = "Pakman: sign-in finished. You can close this tab." if "code" in q else "Pakman: sign-in was not completed."
        else:
            msg = "Pakman is waiting for the sign-in result."
        body = f"<!doctype html><title>Pakman</title><p>{html.escape(msg)}</p>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class LoopbackFlow:
    def __init__(self, http: Http, auth_url: str, token_url: str, client_id: str, scope: str, client_secret: str = "",
                 extra_auth: dict | None = None):
        self.http, self.auth_url, self.token_url = http, auth_url, token_url
        self.client_id, self.scope, self.client_secret = client_id, scope, client_secret
        self.extra_auth = extra_auth or {}
        self.server: http.server.HTTPServer | None = None
        self.verifier = self.state = self.redirect_uri = ""

    def start(self) -> str:
        """Listen on 127.0.0.1 (loopback only) and return the URL the user must open."""
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _Catch)
        self.server.result = None
        self.server.timeout = 0.5
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.verifier, challenge = pkce_pair()
        self.state = secrets.token_urlsafe(24)
        q = {"client_id": self.client_id, "redirect_uri": self.redirect_uri, "response_type": "code", "scope": self.scope,
             "code_challenge": challenge, "code_challenge_method": "S256", "state": self.state, **self.extra_auth}
        return self.auth_url + "?" + urllib.parse.urlencode(q)

    def wait(self, timeout: float = 300, stop=None) -> str:
        if self.server is None:
            raise ConnectorError("sign-in wasn't started", "auth")
        deadline = time.time() + timeout
        try:
            while time.time() < deadline and self.server.result is None:
                if stop is not None and stop.is_set():
                    raise ConnectorError("sign-in cancelled", "auth")
                self.server.handle_request()
            res = self.server.result
        finally:
            self.server.server_close()
        if res is None:
            raise ConnectorError("sign-in timed out (nothing came back from the browser)", "auth")
        if res.get("error"):
            raise ConnectorError(f"sign-in was not completed: {res['error']}"[:200], "auth")
        if not secrets.compare_digest(res.get("state", ""), self.state):
            raise ConnectorError("sign-in result didn't match this request (state mismatch) - ignored", "auth")
        return res["code"]

    def exchange(self, code: str) -> TokenSet:
        r = self.http.request("POST", self.token_url, headers=FORM, retry=False, ok=(200, 400, 401),
                              data=_form({"grant_type": "authorization_code", "code": code, "client_id": self.client_id,
                                          "client_secret": self.client_secret, "redirect_uri": self.redirect_uri,
                                          "code_verifier": self.verifier})).json()
        if r.get("error"):
            raise ConnectorError(f"sign-in failed: {r.get('error_description') or r['error']}"[:300], "auth")
        return token_from(r)


class TokenStore:
    """One connector's OAuth tokens in the vault, refreshed on demand."""

    def __init__(self, connector, vault_key: str, token_url: str, client_id_fn, client_secret_fn=lambda: ""):
        self.c, self.key, self._token_url = connector, vault_key, token_url          # a URL, or a function returning it
        self.client_id_fn, self.client_secret_fn = client_id_fn, client_secret_fn
        self._lock = threading.Lock()

    def load(self) -> TokenSet | None:
        raw = self.c.secret(self.key)
        if not raw:
            return None
        try:
            t = TokenSet.from_json(raw)
        except ValueError:
            return None
        register_secret(t.access_token)
        register_secret(t.refresh_token)
        return t

    def save(self, t: TokenSet) -> None:
        if self.c.vault is None or self.c.vault.locked:
            raise ConnectorError("the vault is locked - unlock it so the sign-in can be stored safely", "locked")
        self.c.vault.set(self.key, t.to_json())

    def present(self) -> bool:
        try:
            return self.c.vault is not None and not self.c.vault.locked and bool(self.c.vault.get(self.key))
        except Exception:  # noqa: BLE001
            return False

    def access_token(self, now: float | None = None) -> str:
        with self._lock:
            t = self.load()
            if t is None:
                raise ConnectorError(f"{self.c.title} isn't signed in. Run: connector.connect {self.c.id}", "needs_setup")
            now = now or time.time()
            if t.expires_at - now > 60:
                return t.access_token
            if not t.refresh_token:
                raise ConnectorError(f"{self.c.title} sign-in expired. Run: connector.connect {self.c.id}", "auth")
            url = self._token_url() if callable(self._token_url) else self._token_url
            r = self.c.http.request("POST", url, headers=FORM, retry=False, ok=(200, 400, 401),
                                    data=_form({"grant_type": "refresh_token", "refresh_token": t.refresh_token,
                                                "client_id": self.client_id_fn(), "client_secret": self.client_secret_fn()})).json()
            if r.get("error"):
                raise ConnectorError(f"{self.c.title} sign-in expired or was revoked ({r['error']}). Run: connector.connect {self.c.id}", "auth")
            nt = token_from(r, old_refresh=t.refresh_token, now=now)
            self.save(nt)
            return nt.access_token

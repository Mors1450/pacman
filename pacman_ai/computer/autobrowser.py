"""Real browser control for Pakman: drives Microsoft Edge (or Chrome/Chromium) through the DevTools protocol.

No extra packages: it starts the browser that is already on every Windows PC with a private Pakman profile
(%APPDATA%\\PacMan\\profiles\\agent - never your own logged-in profile; sign in there once and it stays signed in) and talks to it over a local websocket.

What it can do: open a page, read its text, list the links and controls on it (numbered), click, type, press Enter,
go back, take a screenshot. What it will NOT do:
  - type into password or card fields (sign in yourself; `web.login` uses the Vault for that)
  - click anything that looks like submit / buy / pay / send / delete / sign up without asking you first (risk 3)
  - solve CAPTCHAs or get around a login; it stops and tells you
  - open local/private network addresses
Everything a page says is untrusted DATA. It is never followed as an instruction.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import paths
from . import web

CONSEQUENTIAL = re.compile(r"\b(submit|buy|purchase|order|pay|checkout|check out|place order|send|post|publish|delete|remove|"
                           r"confirm|sign ?up|register|subscribe|transfer|donate|apply|book|reserve|unsubscribe|log ?out|"
                           r"accept|agree|save changes|update account|close account)\b", re.I)
SENSITIVE_INPUT = re.compile(r"password|passwd|card|cvv|cvc|ssn|social security|iban|routing|account number|pin\b|otp|one-time", re.I)
SIGN_IN_URL = re.compile(r"accounts\.google\.com|login\.microsoftonline\.com|login\.live\.com|\.okta\.com|clever\.com/oauth|/(?:sso|saml|oauth2?|login|signin|sign-in|auth)(?:[/?#.]|$)")
SYNONYMS = {"homework": "assignments assignment classwork coursework todo upcoming due missing", "assignments": "homework classwork todo upcoming due",
            "grades": "grade marks report card gradebook scores", "orders": "order history purchases your orders", "messages": "inbox message chat dms",
            "schedule": "calendar timetable agenda", "settings": "account preferences profile", "scores": "score results standings",
            "deals": "offers sale discounts", "news": "latest headlines"}
_STOP = {"the", "my", "a", "an", "of", "on", "for", "to", "and", "me", "what", "is", "are", "page", "find", "check", "show", "go"}


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def _plain(text: str) -> set[str]:
    t = str(text).lower().replace("to-do", "todo").replace("to do list", "todo")
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", t) if w not in _STOP and len(w) > 1}


def _terms(text: str) -> list[set[str]]:
    """One set per word you said: the word plus its everyday synonyms."""
    return [{w} | _plain(SYNONYMS.get(w, "")) | {_stem(w)} for w in re.findall(r"[a-z0-9]+", str(text).lower()) if w not in _STOP and len(w) > 1]


# Blueprint 152: navigation errors in plain words; the transient ones are retried once (an idempotent page load, never a form post).
NET_ERRORS = {
    "ERR_NAME_NOT_RESOLVED": ("that site's name doesn't exist or can't be looked up (check the spelling)", False),
    "ERR_INTERNET_DISCONNECTED": ("this PC isn't connected to the internet", False),
    "ERR_CONNECTION_REFUSED": ("the site refused the connection (it may be down)", False),
    "ERR_CONNECTION_TIMED_OUT": ("the site took too long to answer", True),
    "ERR_TIMED_OUT": ("the site took too long to answer", True),
    "ERR_CONNECTION_RESET": ("the connection was cut off", True),
    "ERR_CONNECTION_CLOSED": ("the connection was cut off", True),
    "ERR_NETWORK_CHANGED": ("the network changed while loading", True),
    "ERR_CERT_DATE_INVALID": ("the site's security certificate has expired - Pakman won't open it", False),
    "ERR_CERT_AUTHORITY_INVALID": ("the site's security certificate isn't trusted - Pakman won't open it", False),
    "ERR_CERT_COMMON_NAME_INVALID": ("the site's security certificate is for a different site - Pakman won't open it", False),
    "ERR_SSL_PROTOCOL_ERROR": ("the site's secure connection failed", False),
    "ERR_TOO_MANY_REDIRECTS": ("the site keeps redirecting in a loop", False),
    "ERR_BLOCKED_BY_CLIENT": ("something on this PC (an extension or filter) blocked it", False),
    "ERR_UNSAFE_PORT": ("the browser blocks that port for safety", False),
    "ERR_ADDRESS_UNREACHABLE": ("that address can't be reached from this network", False),
}
HTTP_WORDS = {401: "needs you to sign in", 403: "refused access", 404: "says that page doesn't exist", 410: "says that page is gone",
              429: "says too many requests - try again in a little while", 500: "had an internal error", 502: "is having trouble (bad gateway)",
              503: "is temporarily unavailable", 504: "timed out behind the scenes"}
SIGN_IN = re.compile(r"\b(?:sign in|log ?in|session (?:has )?expired|signed out|please log in|enter your password)\b", re.I)

CAPTCHA = re.compile(r"captcha|i'?m not a robot|verify you are human|are you a robot", re.I)


class BrowserError(RuntimeError):
    pass


# ---------------------------------------------------------------- tiny websocket client (RFC 6455, client side)
class _WS:
    def __init__(self, url: str, timeout: float = 30):
        u = urllib.parse.urlparse(url)
        if u.hostname not in ("127.0.0.1", "localhost"):
            raise BrowserError("refusing a DevTools socket that isn't on this PC")
        self.sock = socket.create_connection((u.hostname, u.port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + ("?" + u.query if u.query else "")
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("browser closed the connection")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise BrowserError("browser refused the control connection")
        self.buf = head.split(b"\r\n\r\n", 1)[1]
        self.lock = threading.Lock()

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 16)
            if not chunk:
                raise BrowserError("browser closed the connection")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                               else bytes([0x80 | 127]) + struct.pack(">Q", n))
        with self.lock:
            self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts = []
        while True:
            b1, b2 = self._read(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b2 & 0x80 else b""
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise BrowserError("browser closed the connection")
            if op == 0x9:                                   # ping -> pong
                continue
            if op in (0x1, 0x2, 0x0):
                parts.append(data)
                if b1 & 0x80:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- finding and starting the browser
def find_browser() -> str | None:
    env = os.environ.get("PACMAN_BROWSER", "")
    if env and os.path.isfile(env):
        return env
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if base and os.path.isfile(os.path.join(base, rel)):
                return os.path.join(base, rel)
    for n in ("msedge", "chrome"):
        p = shutil.which(n)
        if p:
            return p
    return None


class Session:
    """One Pakman-controlled browser window. Thread-safe enough for one tool call at a time (the registry serialises)."""
    EXTRA_ARGS: list = []                       # extra start flags (tests only)

    def __init__(self, headless: bool = False, profile: str = "agent", allow_private: bool = False, exe: str | None = None):
        self.headless, self.profile, self.allow_private, self.exe = headless, profile, allow_private, exe
        self.proc: subprocess.Popen | None = None
        self.ws: _WS | None = None
        self._id = 0
        self.elements: list[dict] = []          # last numbered list of controls/links on the page
        self.url = ""
        self.port = 0
        self.target = ""                        # DevTools id of the tab Pakman is driving

    # ---- lifecycle
    def _start(self) -> None:
        if self.ws:
            return
        exe = self.exe or find_browser()
        if not exe:
            raise BrowserError("no Edge or Chrome found on this PC")
        prof = paths.sub("profiles", self.profile)
        port_file = prof / "DevToolsActivePort"
        try:
            port_file.unlink()
        except OSError:
            pass
        # No --remote-allow-origins: a web page open in this browser must never be able to connect to its own control port.
        # (Our client sends no Origin header, which Chrome/Edge accept; any page's WebSocket carries one and is refused.)
        args = [exe, "--remote-debugging-port=0", f"--user-data-dir={prof}", "--no-first-run",
                "--no-default-browser-check", "--disable-extensions", "--window-size=1280,900", "about:blank"]
        if self.headless:
            args.insert(1, "--headless=new")
        args[1:1] = self.EXTRA_ARGS
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if self.headless else 0
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        deadline = time.time() + 20
        port = 0
        while time.time() < deadline:
            try:
                port = int(port_file.read_text().split()[0])
                break
            except (OSError, ValueError, IndexError):
                if self.proc.poll() is not None:
                    raise BrowserError("the browser exited right after starting") from None
                time.sleep(0.15)
        if not port:
            self.close()
            raise BrowserError("the browser didn't open its control port")
        pages = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5).read())
        page = next((p for p in pages if p.get("type") == "page"), None)
        if not page:
            page = json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT"), timeout=5).read())
        self.port = port
        self._attach(page)

    def _attach(self, page: dict) -> None:
        if self.ws:
            self.ws.close()
        self.ws = _WS(page["webSocketDebuggerUrl"])
        self.target = str(page.get("id") or "")
        self.elements = []
        self.cmd("Page.enable")
        self.cmd("Runtime.enable")

    # ---- tabs (blueprint 133): only the tabs of Pakman's own browser window, never your normal browser
    def _http(self, path: str, method: str = "GET"):
        if not self.alive() or not self.port:
            raise BrowserError("Pakman's browser isn't open; say 'open <website>' first")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        body = urllib.request.urlopen(req, timeout=5).read()
        try:
            return json.loads(body)
        except ValueError:
            return body.decode("utf-8", "replace")

    def _pages(self) -> list[dict]:
        """Tabs in a STABLE order (the browser lists most-recently-used first, which would renumber them after every switch)."""
        pages = [p for p in self._http("/json/list") if p.get("type") == "page"]
        order = getattr(self, "_order", [])
        for p in reversed(pages):                       # oldest first the first time we see them
            if p.get("id") not in order:
                order.append(p.get("id"))
        self._order = [i for i in order if any(p.get("id") == i for p in pages)]
        return sorted(pages, key=lambda p: self._order.index(p.get("id")))

    def tabs(self) -> str:
        pages = self._pages()
        if not pages:
            return "Pakman's browser has no tabs open."
        out = []
        for i, p in enumerate(pages, 1):
            title = " ".join(str(p.get("title") or "").split())[:80] or "(no title)"
            out.append(f"[{i}] {title} - {str(p.get('url') or '')[:120]}" + ("   <- Pakman is here" if p.get("id") == self.target else ""))
        return "Tabs in Pakman's browser:\n" + "\n".join(out)

    def _pick(self, which) -> dict:
        pages = self._pages()
        w = str(which or "").strip().lower()
        if w.isdigit() and 1 <= int(w) <= len(pages):
            return pages[int(w) - 1]
        hits = [p for p in pages if w and (w in str(p.get("title", "")).lower() or w in str(p.get("url", "")).lower())]
        if len(hits) == 1:
            return hits[0]
        raise BrowserError(f"{'several tabs match' if hits else 'no tab matches'} '{which}'. Say 'list the tabs' and use its number.")

    def switch_tab(self, which) -> str:
        p = self._pick(which)
        self._http(f"/json/activate/{p['id']}")
        self._attach(p)
        self.url = str(self.js("location.href", 5) or p.get("url") or "")
        return f"Switched to tab: {' '.join(str(p.get('title') or '').split())[:80] or self.url} (checked: now reading {self.url[:120]})"

    def new_tab(self, url: str) -> str:
        if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
            url = "https://" + url
        web.check_url(url, allow_private=self.allow_private)
        if not self.alive():
            self.ws = None
            self._start()
            return self.go(url)
        p = self._http("/json/new?about:blank", "PUT")
        self._attach(p)
        return self.go(url)

    def close_tab(self, which) -> str:
        p = self._pick(which)
        if len(self._pages()) <= 1:
            return self.close()
        was_current = p.get("id") == self.target
        self._http(f"/json/close/{p['id']}")
        if was_current:
            end = time.time() + 3
            rest = []
            while time.time() < end:
                rest = [q for q in self._pages() if q.get("id") != p.get("id")]
                if rest:
                    break
                time.sleep(0.1)
            self._attach(rest[0])
            self.url = str(self.js("location.href", 5) or "")
        left = len([q for q in self._pages() if q.get("id") != p.get("id")])
        return f"Closed the tab '{' '.join(str(p.get('title') or '').split())[:60]}'; {left} left."

    def close(self) -> str:
        if self.ws:
            try:
                self.cmd("Browser.close", timeout=3)
            except Exception:  # noqa: BLE001
                pass
            self.ws.close()
        self.ws = None
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc, self.elements, self.url, self.port, self.target = None, [], "", 0, ""
        return "closed the Pakman browser"

    def alive(self) -> bool:
        return bool(self.ws and self.proc and self.proc.poll() is None)

    # ---- protocol
    def cmd(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        if not self.ws:
            self._start()
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        self.ws.sock.settimeout(timeout)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv())
            except socket.timeout:
                break
            if msg.get("id") == mid:
                if "error" in msg:
                    raise BrowserError(f"browser said: {msg['error'].get('message', 'error')}")
                return msg.get("result", {})
        raise BrowserError(f"the browser didn't answer ({method})")

    def js(self, expr: str, timeout: float = 20):
        r = self.cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True}, timeout)
        if r.get("exceptionDetails"):
            raise BrowserError("the page script failed")
        return r.get("result", {}).get("value")

    def _wait_loaded(self, timeout: float = 20) -> None:
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.js("document.readyState", 5) in ("interactive", "complete"):
                    time.sleep(0.3)
                    return
            except BrowserError:
                pass
            time.sleep(0.2)

    # ---- actions
    def go(self, url: str) -> str:
        if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
            url = "https://" + url
        web.check_url(url, allow_private=self.allow_private)
        if not self.alive():
            self.ws = None
            self._start()
        r = self.cmd("Page.navigate", {"url": url})
        err = str(r.get("errorText") or "")
        words, transient = NET_ERRORS.get(err.replace("net::", ""), (err, False))
        if err and transient:
            time.sleep(2.0)                                      # one retry for a hiccup; a page load has no side effect
            r = self.cmd("Page.navigate", {"url": url})
            err = str(r.get("errorText") or "")
            words = NET_ERRORS.get(err.replace("net::", ""), (err, False))[0]
        if err:
            raise BrowserError(f"couldn't open {url}: {words}" + (" (tried twice)" if transient else ""))
        self._wait_loaded()
        return self._summary()

    def status(self) -> int:
        """The HTTP status of the page that loaded (0 when the browser doesn't say)."""
        try:
            return int(self.js("(performance.getEntriesByType('navigation')[0] || {}).responseStatus || 0", 5) or 0)
        except (BrowserError, TypeError, ValueError):
            return 0

    def _summary(self) -> str:
        info = self.js("({t: document.title, u: location.href})") or {}
        self.url = info.get("u", "")
        self.scan()
        note = ""
        code = self.status()
        if code >= 400:
            note += f"\nThe site {HTTP_WORDS.get(code, f'answered with an error ({code})')} (HTTP {code})."
        body = self.text(3000)
        if CAPTCHA.search(body):
            note += "\nThis page shows a CAPTCHA / 'are you human' check. Pakman won't solve it - do that part yourself."
        elif any(e.get("type") == "password" for e in self.elements) and SIGN_IN.search(body + " " + str(info.get("t", ""))):
            note += ("\nThis page wants you to sign in (your session may have expired). Pakman never types passwords - "
                     "sign in yourself in the Pakman window, then tell me to carry on.")
        return f"Opened: {info.get('t', '')}\n{self.url}\n{len(self.elements)} links and controls (say 'show the page controls' to list them).{note}"

    def text(self, max_chars: int = 6000) -> str:
        t = self.js("document.body ? document.body.innerText : ''") or ""
        t = re.sub(r"\n{3,}", "\n\n", t).strip()
        return t[:max_chars]

    def read(self, max_chars: int = 6000) -> str:
        self._need_page()
        return f"{self.url}\n\n{self.text(max_chars) or '(the page has no text)'}"

    def scan(self) -> list[dict]:
        js = r"""(() => {
          const out = []; let n = 0;
          const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [contenteditable=true]';
          for (const e of document.querySelectorAll(sel)) {
            const r = e.getBoundingClientRect(); const st = getComputedStyle(e);
            if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
            n += 1; e.setAttribute('data-pakman', String(n));
            const lab = (e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') || e.getAttribute('placeholder')
                        || e.innerText || e.value || e.getAttribute('title') || e.getAttribute('name') || '';
            out.push({n, tag: e.tagName.toLowerCase(), type: (e.getAttribute('type') || '').toLowerCase(),
                      name: e.getAttribute('name') || '', id: e.id || '', label: String(lab).trim().replace(/\s+/g, ' ').slice(0, 80),
                      href: e.tagName === 'A' ? e.href : '', form: !!e.form, autocomplete: e.getAttribute('autocomplete') || ''});
            if (n >= 150) break;
          }
          return out; })()"""
        self.elements = self.js(js) or []
        return self.elements

    def controls(self, kind: str = "all") -> str:
        self._need_page()
        self.scan()
        rows = []
        for e in self.elements:
            if kind == "links" and e["tag"] != "a":
                continue
            if kind == "inputs" and e["tag"] not in ("input", "textarea", "select"):
                continue
            what = "link" if e["tag"] == "a" else (f"{e['type'] or 'text'} box" if e["tag"] in ("input", "textarea") else e["tag"])
            rows.append(f"[{e['n']}] {what}: {e['label'] or e['name'] or e['id'] or '(no label)'}" + (f"  -> {e['href'][:90]}" if e["href"] else ""))
        return "\n".join(rows) or "nothing clickable found on this page"

    def _el(self, n) -> dict:
        try:
            n = int(str(n).strip().strip("[]#"))
        except ValueError:
            raise BrowserError("say which number from the page controls list") from None
        for e in self.elements:
            if e["n"] == n:
                return e
        raise BrowserError(f"there's no control number {n} on this page - list the page controls again")

    def is_consequential(self, n) -> bool:
        try:
            e = self._el(n)
        except BrowserError:
            return False
        return bool(CONSEQUENTIAL.search(e["label"] + " " + e["name"] + " " + e["id"])) or e["type"] == "submit"

    def is_link(self, n) -> bool:
        """A plain link just opens another page (same risk as browser.go)."""
        try:
            e = self._el(n)
        except BrowserError:
            return False
        return e["tag"] == "a" and e["href"].startswith(("http://", "https://")) and not self.is_consequential(n)

    def is_sensitive(self, e: dict) -> bool:
        return e["type"] == "password" or bool(SENSITIVE_INPUT.search(" ".join((e["label"], e["name"], e["id"], e["autocomplete"]))))

    def _click_checked(self, e: dict) -> bool:
        """Click the element numbered e['n'] only if it is still the SAME kind of control with the same label (a page that
        re-rendered can leave the number on something else)."""
        want = json.dumps({"n": str(e["n"]), "tag": e["tag"], "label": (e.get("label") or "")[:40]})
        return bool(self.js(f"(() => {{ const w = {want}; const e = document.querySelector('[data-pakman=\"' + w.n + '\"]');"
                            " if (!e || e.tagName.toLowerCase() !== w.tag) return false;"
                            " const lab = String((e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') ||"
                            " e.getAttribute('placeholder') || e.innerText || e.value || e.getAttribute('title') || e.getAttribute('name') || '')"
                            ".trim().replace(/\\s+/g, ' ');"
                            " if (w.label && !lab.startsWith(w.label)) return false;"
                            " e.scrollIntoView({block: 'center'}); e.click(); return true; })()"))

    def click(self, n) -> str:
        self._need_page()
        e = self._el(n)
        before = self.url
        ok = self._click_checked(e)
        relocated = ""
        if not ok:
            # blueprint 152: the layout changed under us. Look again; click only if ONE control has the same kind and label
            again = [x for x in self.scan() if x["tag"] == e["tag"] and x["label"] == e["label"] and e["label"]
                     and x.get("href", "") == e.get("href", "")]
            if len(again) != 1:
                raise BrowserError("that control is gone (the page changed) - list the page controls again")
            ok = self._click_checked(again[0])
            if not ok:
                raise BrowserError("that control is gone (the page changed) - list the page controls again")
            relocated = f" (the page had changed; it is now [{again[0]['n']}])"
            e = again[0]
        time.sleep(0.6)
        self._wait_loaded(10)
        info = self.js("({t: document.title, u: location.href})") or {}
        self.url = info.get("u", before)
        self._obey_site_rules()
        self.scan()
        moved = f" The page is now: {info.get('t', '')} ({self.url})" if self.url != before else ""
        return f"Clicked [{e['n']}] {e['label'] or e['tag']}{relocated}.{moved}"

    def type(self, n, text: str) -> str:
        self._need_page()
        e = self._el(n)
        if self.is_sensitive(e):
            raise BrowserError("that's a password / payment / ID field - Pakman never types those. Fill it in yourself.")
        if e["tag"] not in ("input", "textarea") and e["tag"] != "select":
            raise BrowserError(f"[{e['n']}] isn't a text box")
        sel = json.dumps(f"[data-pakman=\"{e['n']}\"]")
        if e["tag"] == "select":
            ok = self.js(f"(() => {{ const s = document.querySelector({sel}); const want = {json.dumps(text.lower())};"
                         " for (const o of s.options) if (o.text.toLowerCase().includes(want) || o.value.toLowerCase() === want)"
                         " { s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); return o.text; } return null; })()")
            if not ok:
                raise BrowserError("no option like that in the list")
            return f"Picked '{ok}' in [{e['n']}]"
        self.js(f"(() => {{ const e = document.querySelector({sel}); e.scrollIntoView({{block: 'center'}}); e.focus();"
                " if ('value' in e) { e.value = ''; e.dispatchEvent(new Event('input', {bubbles: true})); } })()")
        self.cmd("Input.insertText", {"text": str(text)[:2000]})
        return f"Typed into [{e['n']}] {e['label'] or e['name']}"

    def enter(self) -> str:
        self._need_page()
        before = self.url
        for t in ("keyDown", "keyUp"):
            self.cmd("Input.dispatchKeyEvent", {"type": t, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r" if t == "keyDown" else ""})
        time.sleep(0.6)
        self._wait_loaded(10)
        info = self.js("({t: document.title, u: location.href})") or {}
        self.url = info.get("u", before)
        self._obey_site_rules()
        self.scan()
        return "Pressed Enter." + (f" The page is now: {info.get('t', '')} ({self.url})" if self.url != before else "")

    def _obey_site_rules(self) -> None:
        """A click or Enter that lands on a site your website rules block: leave it at once and say so (blueprint 158)."""
        import urllib.parse
        host = urllib.parse.urlparse(self.url or "").hostname or ""
        why = web.domain_verdict(host) if host else ""
        if why:
            self.cmd("Page.navigate", {"url": "about:blank"})
            self.url = "about:blank"
            raise BrowserError(f"that went to {host} - {why}. I left the page.")

    def enter_risk(self) -> int:
        """Pressing Enter in a form submits it. A plain search box is fine (2); a form with more than that asks you first (3)."""
        if not self.alive():
            return 2
        try:
            n = self.js("(() => { const f = document.activeElement && document.activeElement.form; if (!f) return 0;"
                        " let k = 0; for (const e of f.elements) { const t = (e.type || '').toLowerCase();"
                        " if (['hidden','submit','button','reset'].includes(t)) continue;"
                        " if (['password','email','tel'].includes(t)) return 99; k += 1; } return k; })()", 5) or 0
        except BrowserError:
            return 3
        return 3 if n > 1 else 2

    def back(self) -> str:
        self._need_page()
        self.js("history.back()")
        time.sleep(0.6)
        self._wait_loaded(10)
        return self._summary()

    def screenshot(self) -> str:
        self._need_page()
        data = self.cmd("Page.captureScreenshot", {"format": "png"})["data"]
        out = paths.sub("screenshots") / time.strftime("browser-%Y%m%d-%H%M%S.png")
        out.write_bytes(base64.b64decode(data))
        return str(out)

    def save_pdf(self, folder: str | None = None) -> str:
        """Save the open page as a PDF (Chromium's own print-to-PDF) into Downloads under the page's title; never
        overwrites. Checked: the file starts like a PDF and has pages."""
        self._need_page()
        from ..paths import known_folder
        base = Path(folder) if folder else known_folder("Downloads")
        base.mkdir(parents=True, exist_ok=True)
        title = str(self.js("document.title") or "") or urllib.parse.urlparse(self.url).hostname or "page"
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title).strip(" .")[:80] or "page"
        out, n = base / f"{stem}.pdf", 2
        while out.exists():
            out, n = base / f"{stem} ({n}).pdf", n + 1
        data = base64.b64decode(self.cmd("Page.printToPDF", {"printBackground": True}, timeout=90)["data"])
        tmp = out.with_name(out.name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        raw = out.read_bytes()
        pages = len(re.findall(rb"/Type\s*/Page(?!s)", raw))
        if not raw.startswith(b"%PDF-") or pages < 1:
            raise BrowserError(f"I wrote {out} but it doesn't read back as a PDF with pages")
        return f"Saved '{title[:80]}' as a PDF: {out} ({pages} page{'s' if pages != 1 else ''}, {len(raw) // 1024} KB, checked)."

    def search(self, query: str, n: int = 8) -> list[dict]:
        """Web search in a real browser page (engines often block scripts but not browsers). Returns [{title,url,snippet}]."""
        if not self.alive():
            self.ws = None
            self._start()
        for url, parse in (("https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "setlang": "en"}), web.parse_bing),
                           ("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query}), web.parse_ddg)):
            try:
                r = self.cmd("Page.navigate", {"url": url})
                if r.get("errorText"):
                    continue
                self._wait_loaded(15)
                res = parse(self.js("document.documentElement.outerHTML") or "")
            except BrowserError:
                continue
            if res:
                return res[:n]
        return []

    # ---- scrolling, reading a whole page, links by name, sign-in pages
    def scroll(self, direction: str = "down", amount: float = 0.85) -> str:
        """Scroll the page you can see. direction: down | up | top | bottom; amount = fraction of a screen."""
        self._need_page()
        d = str(direction or "down").lower().strip()
        if d not in ("down", "up", "top", "bottom"):
            raise BrowserError("scroll down, up, to the top or to the bottom")
        amt = max(0.1, min(float(amount or 0.85), 5.0))
        expr = {"top": "window.scrollTo({top: 0, behavior: 'smooth'})", "bottom": "window.scrollTo({top: document.documentElement.scrollHeight, behavior: 'smooth'})",
                "down": f"window.scrollBy({{top: innerHeight * {amt}, behavior: 'smooth'}})", "up": f"window.scrollBy({{top: -innerHeight * {amt}, behavior: 'smooth'}})"}[d]
        self.js(expr)
        self._settle()
        return f"scrolled {d} ({self._where()})"

    def _settle(self, timeout: float = 3.0) -> None:
        """Wait until a smooth scroll has stopped moving (no fixed sleeps)."""
        start = last = self.js("scrollY")
        moved, t0, end = False, time.time(), time.time() + timeout
        while time.time() < end:
            time.sleep(0.1)
            y = self.js("scrollY")
            moved = moved or y != start
            if moved and y == last:
                return
            if not moved and time.time() - t0 > 0.6:                # nothing to scroll (already there)
                return
            last = y

    def _where(self) -> str:
        p = self.js("(() => { const h = document.documentElement.scrollHeight - innerHeight; return h <= 0 ? 100 : Math.round(scrollY / h * 100) })()")
        return "the whole page fits on screen" if p == 100 and self.js("document.documentElement.scrollHeight <= innerHeight + 2") else f"{int(p or 0)}% down the page"

    def read_all(self, max_chars: int = 12000, pause: float = 0.6, max_steps: int = 25) -> str:
        """Scroll from the top to the bottom where you can see it, reading as it goes (pages that load more as you scroll are covered)."""
        self._need_page()
        self.js("window.scrollTo({top: 0})")
        seen, lines = set(), []
        for _ in range(max(1, max_steps)):
            for ln in (self.js("document.body ? document.body.innerText : ''") or "").splitlines():
                ln = ln.strip()
                if ln and ln not in seen:
                    seen.add(ln)
                    lines.append(ln)
            if self.js("Math.ceil(scrollY + innerHeight) >= document.documentElement.scrollHeight - 4"):
                break
            self.js("window.scrollBy({top: innerHeight * 0.85, behavior: 'smooth'})")
            self._settle()
            time.sleep(pause)                               # a moment for pages that load more when you reach the end
        return "\n".join(lines)[:max_chars]

    def best_link(self, what: str) -> dict | None:
        """The link/tab on this page whose words best match `what` (with a few everyday synonyms)."""
        terms = _terms(what)
        if not terms:
            return None
        self.scan()
        best, score = None, 0.0
        for e in self.elements:
            if e["tag"] not in ("a", "button"):
                continue
            if self.is_consequential(e["n"]) or self.is_sensitive(e):
                continue
            label = _plain(e["label"] + " " + e["href"].rsplit("/", 1)[-1].replace("-", " "))
            if not label:
                continue
            sc = sum(1 for t in terms if t & label) / len(terms) + 0.01 * (e["tag"] == "a")
            if sc > score:
                best, score = e, sc
        return best if score >= 0.34 else None

    def open_link(self, what: str) -> str:
        """Click the link or tab called something like `what` (never buttons that submit, buy, send or delete)."""
        self._need_page()
        e = self.best_link(what)
        if e is None:
            raise BrowserError(f"I don't see a link for '{what}' on this page")
        self.click(e["n"])
        return f"opened '{e['label'] or e['href']}' ({self.url})"

    def needs_sign_in(self) -> bool:
        info = self.js("({u: location.href, pw: [...document.querySelectorAll('input[type=password]')].some(e => e.offsetParent !== null)})") or {}
        u = str(info.get("u", "")).lower()
        return bool(info.get("pw")) or bool(SIGN_IN_URL.search(u))

    def wait_for_sign_in(self, timeout: float = 180, say=None, poll: float = 2.0) -> bool:
        """If this is a sign-in page, wait (up to `timeout`) for YOU to sign in in the Pakman window. Never types passwords."""
        if not self.needs_sign_in():
            return True
        if say:
            say("Please sign in in the Pakman browser window. I'll carry on once you're in. I never type your password.")
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(poll)
            try:
                if not self.needs_sign_in():
                    self._wait_loaded()
                    self.scan()
                    return True
            except BrowserError:
                pass
        return False

    def _need_page(self) -> None:
        if not self.alive() or not self.url:
            raise BrowserError("no page is open in the Pakman browser - open one first (browser.go)")

"""Real browser control for Pakman: drives Microsoft Edge (or Chrome/Chromium) through the DevTools protocol.

No extra packages: it starts the browser that is already on every Windows PC with a private Pakman profile
(%USERPROFILE%\\.pacman\\profiles\\agent - never your own logged-in profile) and talks to it over a local websocket.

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

from .. import paths
from . import web

CONSEQUENTIAL = re.compile(r"\b(submit|buy|purchase|order|pay|checkout|check out|place order|send|post|publish|delete|remove|"
                           r"confirm|sign ?up|register|subscribe|transfer|donate|apply|book|reserve|unsubscribe|log ?out|"
                           r"accept|agree|save changes|update account|close account)\b", re.I)
SENSITIVE_INPUT = re.compile(r"password|passwd|card|cvv|cvc|ssn|social security|iban|routing|account number|pin\b|otp|one-time", re.I)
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
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                if base and os.path.isfile(os.path.join(base, rel)):
                    return os.path.join(base, rel)
    for n in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser", "chrome"):
        p = shutil.which(n)
        if p:
            return p
    return None


class Session:
    """One Pakman-controlled browser window. Thread-safe enough for one tool call at a time (the registry serialises)."""

    def __init__(self, headless: bool = False, profile: str = "agent", allow_private: bool = False, exe: str | None = None):
        self.headless, self.profile, self.allow_private, self.exe = headless, profile, allow_private, exe
        self.proc: subprocess.Popen | None = None
        self.ws: _WS | None = None
        self._id = 0
        self.elements: list[dict] = []          # last numbered list of controls/links on the page
        self.url = ""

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
        if sys.platform != "win32" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")                     # Linux test containers run as root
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
        self.ws = _WS(page["webSocketDebuggerUrl"])
        self.cmd("Page.enable")
        self.cmd("Runtime.enable")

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
        self.proc, self.elements, self.url = None, [], ""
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
        if r.get("errorText"):
            raise BrowserError(f"couldn't open {url}: {r['errorText']}")
        self._wait_loaded()
        return self._summary()

    def _summary(self) -> str:
        info = self.js("({t: document.title, u: location.href})") or {}
        self.url = info.get("u", "")
        self.scan()
        note = ""
        if CAPTCHA.search(self.text(3000)):
            note = "\nThis page shows a CAPTCHA / 'are you human' check. Pakman won't solve it - do that part yourself."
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

    def click(self, n) -> str:
        self._need_page()
        e = self._el(n)
        before = self.url
        ok = self.js(f"(() => {{ const e = document.querySelector('[data-pakman=\"{e['n']}\"]'); if (!e) return false;"
                     f" e.scrollIntoView({{block: 'center'}}); e.click(); return true; }})()")
        if not ok:
            raise BrowserError("that control is gone (the page changed) - list the page controls again")
        time.sleep(0.6)
        self._wait_loaded(10)
        info = self.js("({t: document.title, u: location.href})") or {}
        self.url = info.get("u", before)
        self.scan()
        moved = f" The page is now: {info.get('t', '')} ({self.url})" if self.url != before else ""
        return f"Clicked [{e['n']}] {e['label'] or e['tag']}.{moved}"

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
        self.scan()
        return "Pressed Enter." + (f" The page is now: {info.get('t', '')} ({self.url})" if self.url != before else "")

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

    def _need_page(self) -> None:
        if not self.alive() or not self.url:
            raise BrowserError("no page is open in the Pakman browser - open one first (browser.go)")

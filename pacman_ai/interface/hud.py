"""Local web HUD: a live dashboard of Pakman in your browser, on THIS computer only.

Security design (it is a web server, so it is treated as hostile territory):
 * binds to 127.0.0.1 only: nothing on your network can connect
 * a random access token (stored in hud_token in Pakman's data folder) is required for everything; it is exchanged once via ?token= for
   an HttpOnly SameSite=Strict cookie and then removed from the URL
 * the Host header must be 127.0.0.1/localhost on our port (blocks DNS-rebinding attacks from web pages you visit)
 * strict Content-Security-Policy, no inline scripts, and the page only ever uses textContent, so text from the web or from files
   (task titles, alerts) can never run as code
 * READ-ONLY by default. Emergency stop is always allowed (it can only make things safer). Approving actions and asking Pakman to
   do things from the web page need `hud.allow_actions: true`, and POSTs also need a custom header + same-origin check (CSRF)
 * request bodies are capped, every string is passed through the secret redactor"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import paths
from ..util import redact, short

MAX_BODY = 8192
MAX_UPLOAD = 28 * 1024 * 1024        # /api/app/upload (a 20 MB file in base64) and /api/app/vault (a password-export .csv)

PAGE = b"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pakman HUD</title><link rel="stylesheet" href="/hud.css"></head><body>
<header><h1>PAC<span>MAN</span></h1><div id="status">connecting...</div><button id="estop">EMERGENCY STOP</button></header>
<main>
<section><h2>System</h2><pre id="sys"></pre></section>
<section><h2>Needs your OK</h2><div id="approvals"></div></section>
<section><h2>Desktop operator</h2><pre id="operator"></pre></section>
<section><h2>Desktop observation</h2><pre id="desktop"></pre></section>
<section><h2>Proactive assistant</h2><pre id="suggestion"></pre></section>
<section><h2>Tasks</h2><div id="tasks"></div></section>
<section><h2>Alerts</h2><div id="alerts"></div></section>
<section><h2>PC health</h2><pre id="health"></pre></section>
<section><h2>Missions</h2><pre id="missions"></pre></section>
<section id="askbox" hidden><h2>Ask Pakman</h2><form id="askform"><input id="ask" maxlength="500" autocomplete="off"><button>Go</button></form><pre id="askout"></pre></section>
<section><h2>Recent events</h2><pre id="events"></pre></section>
</main><script src="/hud.js"></script></body></html>"""

CSS = b"""
:root{color-scheme:dark;--bg:#0b0f14;--card:#121923;--line:#1f2b3a;--fg:#d6e2f0;--dim:#7d8fa5;--accent:#ffd400;--bad:#ff5d5d;--ok:#4cd98a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 ui-monospace,Menlo,Consolas,monospace}
header{display:flex;gap:16px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg)}
h1{margin:0;font-size:18px;letter-spacing:.2em}h1 span{color:var(--accent)}#status{flex:1;color:var(--dim)}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;padding:12px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;min-width:0}
h2{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.12em;color:var(--dim)}
pre{margin:0;white-space:pre-wrap;word-break:break-word}button{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:4px 10px;cursor:pointer}
#estop{border-color:var(--bad);color:var(--bad)}#estop:hover{background:var(--bad);color:#000}input{background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:5px;width:75%}
.row{padding:3px 0;border-bottom:1px solid var(--line)}.ok{color:var(--ok)}.bad{color:var(--bad)}.dim{color:var(--dim)}
"""

JS = b"""
'use strict';
const $ = id => document.getElementById(id);
function rows(el, items, fmt){el.textContent='';if(!items.length){const d=document.createElement('div');d.className='dim';d.textContent='nothing';el.append(d);return}
 for(const it of items){const d=document.createElement('div');d.className='row';fmt(d,it);el.append(d)}}
async function api(path, body){const o=body===undefined?{}:{method:'POST',headers:{'X-PacMan':'1','Content-Type':'application/json'},body:JSON.stringify(body)};
 const r=await fetch(path,o);if(!r.ok)throw new Error(path+' '+r.status);return r.json()}
async function tick(){try{const s=await api('/api/state');
 $('status').textContent='v'+s.version+' | brain: '+s.brain+' | tools: '+s.tools+' | memories: '+s.memories+(s.estop?' | EMERGENCY STOP ACTIVE':'');
 $('status').className=s.estop?'bad':'';$('sys').textContent=s.system;$('health').textContent=s.health;$('missions').textContent=s.missions;
 $('events').textContent=s.events.join('\\n');$('operator').textContent=s.operator;$('desktop').textContent=s.desktop;$('suggestion').textContent=s.suggestion;$('askbox').hidden=!s.actions;
 rows($('tasks'),s.tasks,(d,t)=>{d.textContent='#'+t.id+' ['+t.status+'] '+t.title;d.className='row '+(t.status==='done'?'ok':t.status==='failed'?'bad':'')});
 rows($('alerts'),s.alerts,(d,a)=>{d.textContent=a});
 rows($('approvals'),s.approvals,(d,a)=>{d.textContent='L'+a.level+' '+a.summary+' ';if(s.actions){
  let remember=null;
  if(a.tool==='screen.agent'&&a.level===3){const label=document.createElement('label');label.className='dim';remember=document.createElement('input');remember.type='checkbox';remember.style.width='auto';label.append(remember,document.createTextNode(' Trust this exact desktop task for 30 minutes'));d.append(label)}
  for(const [lab,v] of [['Approve',true],['Deny',false]]){
   const b=document.createElement('button');b.textContent=lab;b.onclick=async()=>{await api('/api/approve',{id:a.id,approve:v,remember:!!(v&&remember&&remember.checked)});tick()};d.append(b)}}})
}catch(e){$('status').textContent='disconnected: '+e.message;$('status').className='bad'}}
$('estop').onclick=async()=>{await api('/api/estop',{});tick()};
$('askform').onsubmit=async e=>{e.preventDefault();const t=$('ask').value.trim();if(!t)return;$('askout').textContent='working...';
 try{const r=await api('/api/ask',{prompt:t});$('askout').textContent=r.answer;$('ask').value=''}catch(x){$('askout').textContent=String(x)}tick()};
tick();setInterval(tick,2500);
"""


def token_path():
    return paths.file("hud_token")


def load_token(create: bool = True) -> str:
    p = token_path()
    try:
        tok = p.read_text(encoding="utf-8").strip()
        if len(tok) >= 32:
            return tok
    except OSError:
        pass
    if not create:
        return ""
    tok = secrets.token_urlsafe(32)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(tok)
    return tok


class HudServer:
    def __init__(self, app, port: int | None = None):
        self.app = app
        self.token = load_token()
        self.port = port if port is not None else int(app.cfg.get("hud.port", 8765))
        self._srv: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.ext = None                                   # optional extra routes (the Windows desktop app plugs its GUI in here)
        self._asks = threading.Semaphore(2)
        self._last_ask = 0.0

    @property
    def actions(self) -> bool:
        return bool(self.app.cfg.get("hud.allow_actions", False))

    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?token={self.token}"

    def face_url(self) -> str:
        """The full-screen face. The token is traded for a cookie on the first request, then the address bar never shows it."""
        return f"http://127.0.0.1:{self.port}/face?token={self.token}"

    # ---- state snapshot for the page (every string redacted and shortened)
    def state(self) -> dict:
        a = self.app
        st = a.status_dict()
        s = a.security.last_sample or {}
        sysl = []
        if s:
            sysl = [f"CPU {s.get('cpu', 0):.0f}%   RAM {s.get('mem_pct', 0):.0f}%   disk {s.get('disk_pct', 0):.0f}%",
                    f"load {'n/a' if not s.get('load') else format(s['load'][0], '.2f')}   temp {s.get('temp') or '-'}"]   # Windows has no load average
            if s.get("battery"):
                sysl.append(f"battery {s['battery']['percent']}% ({s['battery']['status']})")
        r = lambda x, n=200: redact(short(str(x), n))   # noqa: E731
        return {
            "version": st["version"], "brain": st["active_backend"], "tools": st["tools"], "memories": st["memories"],
            "estop": bool(a.guardian.estopped), "actions": self.actions,
            "system": "\n".join(sysl) or "(waiting for first sample)",
            "tasks": [{"id": t.id, "title": r(t.title, 90), "status": t.status} for t in a.board.recent(12)],
            "alerts": [r(x.get("message") or x.get("title") or x, 160) if isinstance(x, dict) else r(x, 160) for x in a.security.alerts(True, 8)],
            "approvals": [{"id": p.id, "tool": p.tool, "level": p.level, "summary": r(p.summary, 160)} for p in a.broker.pending()],
            "operator": self._operator_status(),
            "desktop": self._desktop_context_status(),
            "suggestion": self._suggestion_status(),
            "health": redact(a.health.report())[:900],
            "missions": redact(a.missions.status_text())[:600],
            "events": [r(f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))} {e.get('kind')}", 80) for e in a.bus.recent(10)],
        }

    def _suggestion_status(self) -> str:
        if not self.app.cfg.get("autonomy.suggestions", False):
            return "OFF — no proactive analysis is running."
        events = self.app.bus.recent(100, ("autonomy_suggestion",))
        event = events[-1] if events else None
        if not event:
            return "ON — local-only context suggestions enabled; waiting for a useful suggestion."
        return "ON — latest suggestion for " + redact(short(event.get("app", "desktop"), 40)) + ":\n" + redact(short(event.get("suggestion", ""), 220))

    def _desktop_context_status(self) -> str:
        activity = self.app.activity
        if not activity.enabled():
            return "OFF — no foreground-window observation is running."
        if activity.paused():
            return "PAUSED — foreground-window observation is temporarily paused."
        events = self.app.bus.recent(100, ("desktop_context",))
        event = events[-1] if events else None
        if not event:
            return "ON — waiting for the next foreground-window sample."
        app = "private app" if event.get("app") == "private" else redact(short(event.get("app", ""), 60))
        title = redact(short(event.get("title", ""), 120))
        return f"ON — {app}\n{title}\nOnly app/window title metadata; no screenshots, keys or page contents."

    def _operator_status(self) -> str:
        events = self.app.bus.recent(100, ("screen_session", "screen_step"))
        session = next((e for e in reversed(events) if e.get("kind") == "screen_session"), None)
        if not session or not session.get("active"):
            if session:
                return f"IDLE — last task {session.get('state', 'stopped')} ({session.get('elapsed', 0):.1f}s)"
            return "IDLE — no desktop-control session"
        step = next((e for e in reversed(events) if e.get("kind") == "screen_step" and e.get("ts", 0) >= session.get("ts", 0)), None)
        lines = ["ACTIVE — Pakman has desktop control", "Task: " + redact(short(session.get("goal", ""), 180))]
        if step:
            lines.append(f"Step {step.get('step', '?')}: {short(step.get('action', ''), 40)} — {short(step.get('label', ''), 100)}")
            lines.append("Window: " + redact(short(step.get("window", ""), 100)))
            lines.append("Result: " + ("OK" if step.get("ok") else "failed"))
        lines.append("Emergency Stop remains available above.")
        return "\n".join(lines)

    # ---- http
    def start(self) -> int:
        hud = self

        class H(BaseHTTPRequestHandler):
            server_version = "PakmanHUD"
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            # -- helpers
            def _send(self, code, body: bytes, ctype="application/json", extra=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") or "javascript" in ctype else ""))
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                                            "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code, obj, extra=None):
                self._send(code, json.dumps(obj).encode(), extra=extra)

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").lower()
                return host in (f"127.0.0.1:{hud.port}", f"localhost:{hud.port}")

            def _cookie_token(self) -> str:
                for part in (self.headers.get("Cookie") or "").split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == "pacman_hud":
                        return v
                return ""

            def _authed(self) -> bool:
                auth = self.headers.get("Authorization") or ""
                given = auth[7:] if auth.startswith("Bearer ") else self._cookie_token()
                return bool(given) and hmac.compare_digest(given.encode(), hud.token.encode())

            def _gate(self) -> bool:
                if not self._host_ok():
                    self._json(421, {"error": "bad host"})
                    return False
                return True

            # -- routes
            def do_GET(self):
                if not self._gate():
                    return
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if "token" in q:                                    # one-time exchange: token -> cookie, then strip it from the URL
                    if hmac.compare_digest(q["token"][0].encode(), hud.token.encode()):
                        self._send(303, b"", "text/plain", {"Location": u.path if u.path in ("/", "/face", "/app") else "/", "Set-Cookie":
                                   f"pacman_hud={hud.token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=86400"})
                    else:
                        self._json(401, {"error": "bad token"})
                    return
                if not self._authed():
                    self._send(401, b"Open the HUD with the link from `pacman-ai hud`.", "text/plain")
                    return
                if u.path == "/":
                    self._send(200, PAGE, "text/html")
                elif u.path == "/hud.css":
                    self._send(200, CSS, "text/css")
                elif u.path == "/hud.js":
                    self._send(200, JS, "application/javascript")
                elif u.path == "/face":
                    from .face import PAGE as FACE
                    self._send(200, FACE, "text/html")
                elif u.path == "/face.css":
                    from .face import CSS as FCSS
                    self._send(200, FCSS, "text/css")
                elif u.path == "/face.js":
                    from .face import JS as FJS
                    self._send(200, FJS, "application/javascript")
                elif u.path == "/api/face":
                    from .face import ANGLE_DEFAULT, CREDIT, TITLE
                    snap = hud.app.face.snapshot(str(hud.app.cfg.get("face.captions", "alerts")))
                    try:
                        ang = float(hud.app.cfg.get("face.angle", ANGLE_DEFAULT))
                    except (TypeError, ValueError):
                        ang = ANGLE_DEFAULT
                    self._json(200, {**snap, "angle": max(-180.0, min(180.0, ang)), "title": TITLE, "credit": CREDIT})
                elif u.path == "/api/state":
                    try:
                        self._json(200, hud.state())
                    except Exception as e:  # noqa: BLE001
                        self._json(500, {"error": redact(str(e))[:200]})
                else:
                    r = None
                    if hud.ext is not None:
                        try:
                            r = hud.ext.get(u.path, q)
                        except Exception as e:  # noqa: BLE001 - a broken page must never take the server down
                            r = (500, json.dumps({"error": redact(str(e))[:200]}).encode(), "application/json")
                    if r is not None:
                        self._send(*r)
                    else:
                        self._json(404, {"error": "not found"})

            def do_POST(self):
                if not self._gate():
                    return
                if not self._authed():
                    self._json(401, {"error": "unauthorised"})
                    return
                if self.headers.get("X-PacMan") != "1":
                    self._json(403, {"error": "missing header"})
                    return
                origin = self.headers.get("Origin")
                if origin and origin not in (f"http://127.0.0.1:{hud.port}", f"http://localhost:{hud.port}"):
                    self._json(403, {"error": "cross-origin"})
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > (MAX_UPLOAD if self.path.split("?")[0] in ("/api/app/upload", "/api/app/vault") else MAX_BODY):
                        self._json(413, {"error": "too large"})
                        return
                    body = json.loads(self.rfile.read(n) or b"{}")
                    if not isinstance(body, dict):
                        raise ValueError
                except ValueError:
                    self._json(400, {"error": "bad json"})
                    return
                path = urlparse(self.path).path
                if path == "/api/estop":                            # always allowed: it can only make things safer
                    hud.app.guardian.emergency_stop("web hud")
                    self._json(200, {"ok": True})
                elif path in ("/api/approve", "/api/ask") and not hud.actions:
                    self._json(403, {"error": "the HUD is read-only. Set hud.allow_actions to true to allow this."})
                elif path == "/api/approve":
                    ok = hud.app.broker.resolve(int(body.get("id", -1)), bool(body.get("approve")), bool(body.get("remember", False)))
                    self._json(200, {"ok": bool(ok)})
                elif path == "/api/ask":
                    prompt = str(body.get("prompt", ""))[:500].strip()
                    if not prompt or time.time() - hud._last_ask < 1.0 or not hud._asks.acquire(blocking=False):
                        self._json(429, {"error": "slow down"})
                        return
                    hud._last_ask = time.time()
                    try:
                        res = hud.app.ask(prompt, source="user")
                        self._json(200, {"answer": redact(res.answer)[:2000], "ok": res.ok})
                    finally:
                        hud._asks.release()
                else:
                    r = None
                    if hud.ext is not None:
                        try:
                            r = hud.ext.post(path, body)
                        except Exception as e:  # noqa: BLE001
                            r = (500, {"error": redact(str(e))[:200]})
                    if r is not None:
                        self._json(*r)
                    else:
                        self._json(404, {"error": "not found"})

        self._srv = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self._srv.daemon_threads = True
        self.port = self._srv.server_address[1]
        self._thread = threading.Thread(target=self._srv.serve_forever, name="pacman-hud", daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

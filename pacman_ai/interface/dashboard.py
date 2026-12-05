"""The PacMan dashboard: a live, full-terminal HUD built on curses (no web server, no URL).

 ┌ SYSTEM ┐  ┌ chat / commands ─────────┐  ┌ LIVE TASKS ┐
 │ gauges │  │ you › open firefox       │  │ ⠋ #4 research…
 │ SECURITY  │ pacman › done            │  │ EVENTS
 └────────┘  └──────────────────────────┘  └────────────┘

Keys: Enter send | PgUp/PgDn scroll | Up/Down history | Ctrl-X EMERGENCY STOP | F5 listen once | Ctrl-D quit
Approval dialogs pop up over everything: Y approve | N deny | A approve & remember for this session.
"""
from __future__ import annotations

import curses
import locale
import queue
import textwrap
import threading
import time
from collections import deque

from ..computer.sysinfo import fmt_uptime
from ..security.approvals import LEVEL_NAMES
from ..util import human_bytes, short
from . import commands

SPARK = "▁▂▃▄▅▆▇█"
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
LOGO = "◖ PACMAN v2"


class Dashboard:
    def __init__(self, app):
        locale.setlocale(locale.LC_ALL, "")
        self.app = app
        self.utf = "UTF" in (locale.getpreferredencoding() or "").upper()
        self.chat: list[tuple[str, str]] = []
        self.events: deque = deque(maxlen=300)
        self.buf, self.cur = "", 0
        self.hist: list[str] = []
        self.hidx: int | None = None
        self.scroll = 0
        self.q: queue.Queue = queue.Queue()
        self.busy = 0
        self.quit = False
        self.lock = threading.RLock()
        self.cpu_hist: deque = deque(maxlen=120)
        self.flash = ("", 0.0)
        self.seen_approvals: set[int] = set()
        self.scr = None
        self.tick = 0
        app.bus.subscribe(self.on_event)
        app.voice_sink = lambda text: self.submit(text, voice=True)

    # ------------------------------------------------------------------ events
    def add(self, kind: str, text: str) -> None:
        with self.lock:
            self.chat.append((kind, text))
            self.chat = self.chat[-400:]
            self.scroll = 0

    def log(self, text: str) -> None:
        self.events.append((time.time(), text))

    def on_event(self, ev: dict) -> None:
        k = ev["kind"]
        if k == "assistant_say":
            self.add("say", ev["text"])
        elif k == "tool_start":
            self.log("▸ " + ev["summary"][:60])
        elif k == "tool_end":
            self.log(("✔ " if ev["ok"] else "✘ ") + ev["tool"])
        elif k == "alert":
            self.log(f"! [{ev['sev']}] {ev['message'][:60]}")
            if ev["sev"] in ("medium", "high"):
                self.add("alert", f"[{ev['sev'].upper()}] {ev['source']}: {ev['message']}")
        elif k == "reminder":
            self.add("remind", ev["text"])
            self.flash = (f"Reminder: {ev['text']}", time.time() + 8)
            self.beep()
        elif k == "background_done":
            self.add("bg", f"background task {ev['status']}: {ev['prompt']}\n{ev['result']}")
        elif k == "research_progress":
            self.log("search: " + ev["text"][:56])
        elif k == "estop":
            self.add("alert", "EMERGENCY STOP engaged. Type /resume to lift it.")
            self.beep()
        elif k == "resume":
            self.add("sys", "Emergency stop lifted.")
        elif k == "approval_request":
            self.beep()
        elif k == "voice_heard":
            self.add("you", "🎤 " + ev["text"])
        elif k == "voice_wake":
            self.log("🎤 wake word heard")
        elif k == "trigger":
            self.add("sys", f"trigger fired: {ev['name']} ({ev['detail']})")

    def beep(self) -> None:
        try:
            curses.beep()
        except curses.error:
            pass

    # ------------------------------------------------------------------ input handling
    def submit(self, text: str, voice: bool = False) -> None:
        text = text.strip()
        if not text:
            return
        if not voice:
            self.add("you", text)
        if text.startswith(("/estop", "/resume", "/cancel", "/quit", "/exit")):
            threading.Thread(target=self._work, args=(text,), daemon=True).start()   # never wait behind a running task
        else:
            self.q.put((text, voice))

    def _work(self, text: str, voice: bool = False) -> None:
        app = self.app
        self.busy += 1
        try:
            out = commands.handle(app, text) if text.startswith("/") else None
            if out == commands.QUIT:
                self.quit = True
            elif out is not None:
                self.add("sys", out)
            else:
                res = app.ask(text, approver=app.broker)
                self.add("ai" if res.ok else "sys", res.answer)
                if app.voice and app.cfg.get("voice.speak_replies", True):
                    app.voice.speak(res.answer, follow=voice)
        except Exception as e:  # noqa: BLE001 - never let the UI thread die
            self.add("sys", f"error: {type(e).__name__}: {e}")
        finally:
            self.busy -= 1

    def _worker(self) -> None:
        while not self.quit:
            try:
                text, voice = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            self._work(text, voice)

    def on_key(self, ch) -> None:
        pending = self.app.broker.pending()
        if isinstance(ch, str) and ch == "\x18":                      # Ctrl-X: emergency stop, always works
            self.submit("/estop")
            return
        if pending:
            if isinstance(ch, str) and ch.lower() in "yna" and len(ch) == 1:
                self.app.broker.resolve(pending[0].id, ch.lower() != "n", remember=(ch.lower() == "a"))
            return
        if ch == curses.KEY_RESIZE:
            return
        if isinstance(ch, int):
            if ch in (curses.KEY_BACKSPACE, 127, 8):
                self._backspace()
            elif ch == curses.KEY_DC:
                self.buf = self.buf[:self.cur] + self.buf[self.cur + 1:]
            elif ch == curses.KEY_LEFT:
                self.cur = max(0, self.cur - 1)
            elif ch == curses.KEY_RIGHT:
                self.cur = min(len(self.buf), self.cur + 1)
            elif ch == curses.KEY_HOME:
                self.cur = 0
            elif ch == curses.KEY_END:
                self.cur = len(self.buf)
            elif ch == curses.KEY_UP:
                self._history(-1)
            elif ch == curses.KEY_DOWN:
                self._history(1)
            elif ch == curses.KEY_PPAGE:
                self.scroll += 8
            elif ch == curses.KEY_NPAGE:
                self.scroll = max(0, self.scroll - 8)
            elif ch == curses.KEY_ENTER:
                self._enter()
            elif ch == curses.KEY_F5:
                self.add("sys", self.app.start_voice() if not (self.app.voice and self.app.voice.listening) else "already listening - say 'PacMan'")
            return
        if ch in ("\n", "\r"):
            self._enter()
        elif ch in ("\x7f", "\b"):
            self._backspace()
        elif ch == "\x04":                                            # Ctrl-D
            if not self.buf:
                self.quit = True
        elif ch == "\x15":                                            # Ctrl-U
            self.buf, self.cur = "", 0
        elif ch == "\x17":                                            # Ctrl-W
            left = self.buf[:self.cur].rstrip()
            cut = left.rfind(" ") + 1
            self.buf, self.cur = self.buf[:cut] + self.buf[self.cur:], cut
        elif ch == "\x0c":                                            # Ctrl-L
            self.scr.clear()
        elif ch == "\x01":
            self.cur = 0
        elif ch == "\x05":
            self.cur = len(self.buf)
        elif len(ch) == 1 and ch >= " ":
            self.buf = self.buf[:self.cur] + ch + self.buf[self.cur:]
            self.cur += 1

    def _backspace(self):
        if self.cur > 0:
            self.buf = self.buf[:self.cur - 1] + self.buf[self.cur:]
            self.cur -= 1

    def _history(self, d: int):
        if not self.hist:
            return
        self.hidx = len(self.hist) - 1 if self.hidx is None and d < 0 else (None if self.hidx is None else self.hidx + d)
        if self.hidx is not None and self.hidx >= len(self.hist):
            self.hidx = None
        self.buf = self.hist[self.hidx] if self.hidx is not None else ""
        self.cur = len(self.buf)

    def _enter(self):
        text, self.buf, self.cur, self.hidx = self.buf.strip(), "", 0, None
        if text:
            self.hist.append(text)
            self.submit(text)

    # ------------------------------------------------------------------ drawing helpers
    def put(self, y, x, s, attr=0, maxw=None):
        H, W = self.scr.getmaxyx()
        if y < 0 or y >= H or x >= W:
            return
        n = min(maxw if maxw is not None else W - x, W - x - (1 if y == H - 1 else 0))
        if n <= 0:
            return
        try:
            self.scr.addnstr(y, x, s, n, attr)
        except curses.error:
            pass

    def box(self, y, x, h, w, title="", attr=None):
        attr = self.col(6) if attr is None else attr
        if h < 3 or w < 6:
            return
        tl, tr, bl, br, hz, vt = ("┌", "┐", "└", "┘", "─", "│") if self.utf else ("+", "+", "+", "+", "-", "|")
        self.put(y, x, tl + hz * (w - 2) + tr, attr)
        self.put(y + h - 1, x, bl + hz * (w - 2) + br, attr)
        for i in range(1, h - 1):
            self.put(y + i, x, vt, attr)
            self.put(y + i, x + w - 1, vt, attr)
        if title:
            self.put(y, x + 2, f" {title} ", curses.A_BOLD | self.col(1), w - 4)

    @staticmethod
    def col(n: int) -> int:
        try:
            return curses.color_pair(n)
        except curses.error:
            return 0

    def bar(self, y, x, w, pct):
        pct = max(0.0, min(100.0, pct))
        filled = int(round(w * pct / 100))
        c = self.col(2) if pct < 60 else (self.col(3) if pct < 85 else self.col(4))
        full, empty = ("█", "░") if self.utf else ("#", "-")
        self.put(y, x, full * filled, c | curses.A_BOLD, w)
        self.put(y, x + filled, empty * (w - filled), self.col(6), w - filled)

    def spark(self, values, w):
        vals = list(values)[-w:]
        if not self.utf:
            return "".join(".:-=+*#%@"[min(8, int(v / 11.2))] for v in vals)
        return "".join(SPARK[min(7, int(v / 12.5))] for v in vals)

    # ------------------------------------------------------------------ panels
    def draw_header(self, W):
        app = self.app
        st = app.security.status()
        lvl = st["level"]
        c = {"GREEN": 2, "YELLOW": 3, "RED": 4, "ESTOP": 4}.get(lvl, 3)
        self.put(0, 0, " " * W, curses.A_REVERSE)
        self.put(0, 1, LOGO, curses.A_REVERSE | curses.A_BOLD)
        mid = f"brain: {app.router.active_label()}  ·  tasks: {len(app.board.active())}  ·  autonomy: {app.cfg.get('security.autonomy')}"
        self.put(0, max(16, (W - len(mid)) // 2), mid, curses.A_REVERSE)
        right = f"GUARDIAN {lvl}  {time.strftime('%H:%M:%S')} "
        self.put(0, W - len(right) - 1, right, curses.A_REVERSE | self.col(c) | curses.A_BOLD)

    def draw_system(self, y, x, h, w):
        s = self.app.security.last_sample
        self.box(y, x, h, w, "SYSTEM")
        if not s:
            self.put(y + 1, x + 2, "sampling…", self.col(6))
            return
        self.cpu_hist.append(s["cpu"])
        iw, bw = w - 4, max(6, w - 15)
        r = y + 1
        self.put(r, x + 2, "CPU", self.col(1))
        self.bar(r, x + 6, bw, s["cpu"])
        self.put(r, x + 7 + bw, f"{s['cpu']:3.0f}%", curses.A_BOLD)
        self.put(r + 1, x + 2, self.spark(self.cpu_hist, iw), self.col(5), iw)
        self.put(r + 2, x + 2, "MEM", self.col(1))
        self.bar(r + 2, x + 6, bw, s["mem_pct"])
        self.put(r + 2, x + 7 + bw, f"{s['mem_pct']:3.0f}%", curses.A_BOLD)
        self.put(r + 3, x + 2, "DSK", self.col(1))
        self.bar(r + 3, x + 6, bw, s["disk_pct"])
        self.put(r + 3, x + 7 + bw, f"{s['disk_pct']:3.0f}%", curses.A_BOLD)
        self.put(r + 4, x + 2, f"NET ↓ {human_bytes(s['rx_bps'])}/s", self.col(2), iw)
        self.put(r + 5, x + 2, f"    ↑ {human_bytes(s['tx_bps'])}/s", self.col(3), iw)
        self.put(r + 6, x + 2, f"LOAD {s['load'][0]:.2f} {s['load'][1]:.2f} {s['load'][2]:.2f}", 0, iw)
        self.put(r + 7, x + 2, f"UP {fmt_uptime(s['uptime'])} · {s['cores']} cores", 0, iw)
        extra = []
        if s.get("temp") is not None:
            extra.append(f"{s['temp']:.0f}°C")
        if s.get("battery"):
            extra.append(f"BAT {s['battery']['percent']}%")
        if extra and h > 10:
            self.put(r + 8, x + 2, "  ".join(extra), self.col(3), iw)

    def draw_security(self, y, x, h, w):
        app = self.app
        st = app.security.status()
        self.box(y, x, h, w, "SECURITY")
        iw, r = w - 4, y + 1
        lvl = st["level"]
        c = {"GREEN": 2, "YELLOW": 3}.get(lvl, 4)
        dot = "●" if self.utf else "*"
        self.put(r, x + 2, f"{dot} GUARDIAN {'ARMED' if lvl == 'GREEN' else lvl}", self.col(c) | curses.A_BOLD, iw)
        self.put(r + 1, x + 2, ("✔ audit trail intact" if st["audit_ok"] else "✘ AUDIT TAMPERED") if self.utf else ("audit ok" if st["audit_ok"] else "AUDIT TAMPERED"),
                 self.col(2 if st["audit_ok"] else 4), iw)
        self.put(r + 2, x + 2, f"sandbox {st['sandbox']} · vault {st['vault']}", 0, iw)
        a = st["alerts"]
        self.put(r + 3, x + 2, f"alerts  H:{a.get('high', 0)} M:{a.get('medium', 0)} L:{a.get('low', 0)}",
                 self.col(4 if a.get("high") else (3 if a.get("medium") else 2)), iw)
        self.put(r + 4, x + 2, f"procs {st['processes']} · open ports {st['listeners']}", 0, iw)
        alerts = app.security.alerts(True, max(0, h - 8))
        for i, al in enumerate(alerts[: max(0, h - 7)]):
            self.put(r + 5 + i, x + 2, f"{'!' if al['sev'] == 'high' else '·'} {al['message']}",
                     self.col(4 if al["sev"] == "high" else 3), iw)

    def draw_tasks(self, y, x, h, w):
        self.box(y, x, h, w, "LIVE TASKS")
        iw, r = w - 4, y + 1
        tasks = self.app.board.recent(max(1, h - 2))
        active = [t for t in tasks if t.status in ("running", "waiting")]
        rest = [t for t in tasks if t not in active]
        row = 0
        spin = SPIN[self.tick % len(SPIN)] if self.utf else "|/-\\"[self.tick % 4]
        for t in active + rest:
            if row >= h - 2:
                break
            icon, c = {"running": (spin, 1), "waiting": ("?", 3), "done": ("✔" if self.utf else "v", 2),
                       "failed": ("✘" if self.utf else "x", 4), "cancelled": ("-", 3)}.get(t.status, ("·", 0))
            self.put(r + row, x + 2, f"{icon} #{t.id} {t.title}", self.col(c) | (curses.A_BOLD if t.status == "running" else 0), iw - 6)
            self.put(r + row, x + w - 7, f"{t.elapsed:4.0f}s", self.col(6))
            row += 1
            if t.status == "running" and t.steps and row < h - 2:
                self.put(r + row, x + 4, short(t.steps[-1], iw - 3), self.col(6) | curses.A_DIM, iw - 3)
                row += 1
        if row == 0:
            self.put(r, x + 2, "idle - all quiet", self.col(6))
        for pr in self.app.broker.pending():
            pass

    def draw_events(self, y, x, h, w):
        self.box(y, x, h, w, "EVENTS")
        iw = w - 4
        for i, (ts, text) in enumerate(list(self.events)[-(h - 2):]):
            self.put(y + 1 + i, x + 2, f"{time.strftime('%H:%M:%S', time.localtime(ts))} {text}", self.col(6), iw)

    PREFIX = {"you": ("you › ", 2, curses.A_BOLD), "ai": ("pacman › ", 1, curses.A_BOLD), "say": ("  … ", 6, 0), "sys": ("  ▪ ", 3, 0),
              "bg": ("  ✔ ", 5, 0), "alert": ("  ▲ ", 4, curses.A_BOLD), "remind": ("  ⏰ ", 3, curses.A_BOLD)}

    def draw_chat(self, y, x, h, w):
        self.box(y, x, h, w, "PACMAN")
        iw, ih = w - 4, h - 2
        lines: list[tuple[str, int, int]] = []
        with self.lock:
            entries = list(self.chat[-120:])
        for kind, text in entries:
            prefix, c, attr = self.PREFIX.get(kind, ("  ", 0, 0))
            if not self.utf:
                prefix = prefix.replace("›", ">").replace("…", "..").replace("▪", "-").replace("✔", "v").replace("▲", "!").replace("⏰", "*")
            pad = " " * len(prefix)
            first = True
            for para in text.split("\n"):
                wrapped = textwrap.wrap(para, max(10, iw - len(prefix)), replace_whitespace=False, drop_whitespace=False) or [""]
                for seg in wrapped:
                    lines.append(((prefix if first else pad) + seg, c, attr if first else 0))
                    first = False
        self.scroll = min(self.scroll, max(0, len(lines) - ih))
        end = len(lines) - self.scroll
        for i, (txt, c, attr) in enumerate(lines[max(0, end - ih):end]):
            self.put(y + 1 + i, x + 2, txt, self.col(c) | attr, iw)
        if self.scroll:
            self.put(y + h - 1, x + w - 18, f" ↑ scrolled {self.scroll} ", self.col(3))

    def draw_modal(self, H, W):
        pend = self.app.broker.pending()
        if not pend:
            return
        r = pend[0]
        w = min(W - 4, 76)
        body = [f"action : {r.tool}"] + [f"detail : {l}" for l in textwrap.wrap(r.summary, w - 14)[:3]] + \
               [f"why    : {l}" for l in textwrap.wrap(r.reason, w - 14)[:3]] + ["", f"source : {r.source}   waiting: {int(time.time() - r.created)}s"]
        h = len(body) + 5
        y, x = max(1, (H - h) // 2), max(0, (W - w) // 2)
        for i in range(h):
            self.put(y + i, x, " " * w, curses.A_REVERSE)
        lvl = LEVEL_NAMES.get(r.level, str(r.level))
        warn = self.col(4) if r.level >= 3 else self.col(3)
        self.box(y, x, h, w, f"APPROVAL REQUIRED - {lvl} RISK" + (f"  (+{len(pend) - 1} more)" if len(pend) > 1 else ""), warn | curses.A_BOLD)
        for i, line in enumerate(body):
            self.put(y + 2 + i, x + 3, line, 0, w - 6)
        keys = "[Y] approve   [N] deny" + ("   [A] approve & remember this session" if r.level <= 2 else "")
        self.put(y + h - 2, x + 3, keys, curses.A_BOLD | self.col(2), w - 6)

    # ------------------------------------------------------------------ frame
    def draw(self):
        scr = self.scr
        scr.erase()
        H, W = scr.getmaxyx()
        self.tick += 1
        if H < 12 or W < 44:
            self.put(0, 0, "PacMan: terminal too small - enlarge the window (min 44x12)")
            scr.refresh()
            return
        self.draw_header(W)
        bh = H - 3
        if W >= 104 and H >= 28:
            L, R = 32, 38
            self.draw_system(1, 0, 11, L)
            self.draw_security(12, 0, bh - 11, L)
            self.draw_chat(1, L, bh, W - L - R)
            th = max(8, bh * 5 // 9)
            self.draw_tasks(1, W - R, th, R)
            self.draw_events(1 + th, W - R, bh - th, R)
        else:
            s, st = self.app.security.last_sample, self.app.security.status()
            if s:
                line = (f"CPU {s['cpu']:3.0f}%  MEM {s['mem_pct']:3.0f}%  DSK {s['disk_pct']:3.0f}%  ↓{human_bytes(s['rx_bps'])}/s  "
                        f"tasks {len(self.app.board.active())}  guardian {st['level']}")
                self.put(1, 1, line, self.col(1))
            self.draw_chat(2, 0, bh - 1, W)
        iy = H - 2
        prompt = "you › " if self.utf else "you > "
        self.put(iy, 0, prompt, self.col(2) | curses.A_BOLD)
        avail = W - len(prompt) - 12
        view_start = max(0, self.cur - avail + 1)
        self.put(iy, len(prompt), self.buf[view_start:view_start + avail], 0, avail)
        if self.busy:
            spin = SPIN[self.tick % len(SPIN)] if self.utf else "|/-\\"[self.tick % 4]
            self.put(iy, W - 11, f"{spin} working", self.col(1) | curses.A_BOLD)
        msg, until = self.flash
        footer = msg if (msg and time.time() < until) else "Ctrl-X EMERGENCY STOP · Enter send · PgUp/PgDn scroll · F5 voice · /help · Ctrl-D quit"
        self.put(H - 1, 0, footer, (self.col(3) | curses.A_BOLD) if (msg and time.time() < until) else (self.col(6) | curses.A_DIM), W)
        self.draw_modal(H, W)
        try:
            scr.move(iy, min(W - 1, len(prompt) + (self.cur - view_start)))
        except curses.error:
            pass
        scr.refresh()

    # ------------------------------------------------------------------ run
    def _main(self, scr):
        self.scr = scr
        curses.curs_set(1)
        scr.keypad(True)
        scr.timeout(100)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            for i, fg in enumerate((curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_RED,
                                    curses.COLOR_MAGENTA, curses.COLOR_BLUE), 1):
                curses.init_pair(i, fg, bg)
        app = self.app
        label = app.router.active_label()
        self.add("sys", f"PacMan online. Brain: {label}. {len(app.registry.names())} tools loaded, sandbox: {app.sandbox.mode}. Type /help.")
        if label == "offline":
            self.add("sys", "No AI model connected - offline command mode. Install Ollama or run `pacman-ai setup` to add an API key.")
        threading.Thread(target=self._worker, daemon=True).start()
        if app.cfg.get("briefing.on_start", True):
            threading.Thread(target=self._startup_briefing, daemon=True).start()
        while not self.quit:
            self.draw()
            try:
                ch = scr.get_wch()
            except curses.error:
                ch = None
            except KeyboardInterrupt:
                break
            if ch is not None:
                try:
                    self.on_key(ch)
                except Exception as e:  # noqa: BLE001
                    self.add("sys", f"ui error: {type(e).__name__}: {e}")

    def _startup_briefing(self) -> None:
        try:
            from ..core import briefing
            spoken, full = briefing.build(self.app)
            self.add("ai", full)
            if self.app.voice and self.app.cfg.get("briefing.speak_on_start", True) and self.app.cfg.get("voice.speak_replies", True):
                time.sleep(1.5)
                self.app.voice.speak(spoken)
        except Exception as e:  # noqa: BLE001
            self.add("sys", f"briefing unavailable: {type(e).__name__}: {e}")

    def run(self) -> None:
        self.app.start_services(security=True, automation=True, api=True)
        try:
            curses.wrapper(self._main)
        finally:
            self.app.stop_services()

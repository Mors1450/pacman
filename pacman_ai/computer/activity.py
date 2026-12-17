"""Activity timeline: a private, local memory of WHAT YOU WERE DOING ("what did I work on this afternoon?", "how long was I on that forum?").

What it records, every few seconds while you're at the computer: the program in front and its window title. That's all.
  * No screenshots, no keystrokes, no page contents (screen TEXT is the separate, optional `history.screen` feature).
  * OFF until you turn it on (`activity.enabled`). When it's on, Pakman says so at start and the status line shows it.
  * Banking, password-manager, sign-in and private-browsing windows are recorded as "(private window)" with no title.
  * Secrets that look like keys/passwords inside a title are masked. Nothing is recorded while you're idle, paused, or after an emergency stop.
  * "pause activity for an hour", "forget the last 30 minutes", "clear my activity" - all work. Entries expire after `activity.keep_days` (30).
  * It never leaves your PC."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

from ..util import redact, short
from .history import SENSITIVE_WINDOW

CATEGORIES = [
    ("browser", r"firefox|chrom|brave|edge|vivaldi|opera|librewolf|tor browser|safari"),
    ("terminal", r"terminal|konsole|xterm|alacritty|kitty|tilix|terminator|urxvt|\bbash\b|\bzsh\b|\bfish\b|tmux"),
    ("code", r"code|vim|nvim|emacs|jetbrains|pycharm|intellij|sublime|kate|gedit|geany|neovim|atom"),
    ("chat", r"discord|slack|telegram|signal|whatsapp|element|teams|zoom|skype"),
    ("media", r"vlc|mpv|spotify|youtube|netflix|twitch|rhythmbox|audacious|totem"),
    ("files", r"nautilus|thunar|dolphin|nemo|pcmanfm|files"),
    ("docs", r"libreoffice|writer|calc|impress|okular|evince|zathura|pdf|obsidian|notion|joplin"),
    ("security", r"wireshark|burp|metasploit|nmap|zenmap|ghidra|ida|hashcat|john|aircrack|kismet|autopsy"),
]
FILLER = {"the", "a", "an", "my", "that", "this", "those", "page", "site", "website", "tab", "window", "thing", "of", "on", "in", "at", "to", "and", "or", "for", "about"}
PRIVATE_TITLE = "(private window)"
MIN_SEGMENT = 5.0


def categorize(app: str, title: str = "") -> str:
    hay = f"{app} {title}".lower()
    for name, pat in CATEGORIES:
        if re.search(pat, hay):
            return name
    return "other"


def dur(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60} min"
    return f"{s / 3600:.1f} h"


def parse_span(text: str, now: float | None = None) -> tuple[float, float, str]:
    """'this afternoon' / 'yesterday' / 'last hour' / 'this week' -> (start, end, label). Defaults to today."""
    now = now or time.time()
    low = (text or "").lower()
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))

    def at(day_offset: int, hour: int) -> float:
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + day_offset, hour, 0, 0, 0, 0, -1))
    start, end, label = _span(low, now, midnight, at)
    return start, max(start, end), label


def _span(low: str, now: float, midnight: float, at) -> tuple[float, float, str]:
    m = re.search(r"(?:last|past)\s+(\d+)\s*(minute|min|hour|hr|day)s?", low)
    if m:
        n = int(m.group(1)) * {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}[m.group(2)]
        return now - n, now, f"the last {m.group(1)} {m.group(2)}(s)"
    if re.search(r"last hour|past hour|an hour ago", low):
        return now - 3600, now, "the last hour"
    if "yesterday" in low:
        return midnight - 86400, midnight, "yesterday"
    if re.search(r"this week|past week|last week|the week", low):
        return now - 7 * 86400, now, "the past 7 days"
    if "this morning" in low or re.search(r"\bmorning\b", low):
        return midnight, min(now, at(0, 12)), "this morning"
    if "afternoon" in low:
        return at(0, 12), min(now, at(0, 18)), "this afternoon"
    if re.search(r"tonight|this evening|\bevening\b|last night", low):
        return at(0, 18), now, "this evening"
    return midnight, now, "today"


@dataclass
class Segment:
    start: float
    end: float
    app: str
    title: str

    @property
    def secs(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def kind(self) -> str:
        return categorize(self.app, self.title)


class Activity:
    def __init__(self, db, cfg, window=None, app_name=None, idle=None, notify=None, estopped=None, now=time.time, on_change=None):
        self.db, self.cfg, self.now = db, cfg, now
        self.window, self.app_name, self.idle, self.notify, self.on_change = window, app_name, idle, notify, on_change
        self.estopped = estopped or (lambda: False)
        self._paused_until = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._open: int | None = None
        self._last_context: tuple[str, str] | None = None
        db.script("""
        CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, start REAL, end REAL, app TEXT, title TEXT);
        CREATE INDEX IF NOT EXISTS activity_start ON activity(start);
        """)

    # ---- switches
    def enabled(self) -> bool:
        return bool(self.cfg.get("activity.enabled", False))

    def paused(self) -> bool:
        return self.now() < self._paused_until or bool(self.cfg.get("activity.paused", False))

    def pause(self, minutes: float) -> str:
        if minutes <= 0:
            self._paused_until = 0.0
            return "Activity tracking resumed." if self.enabled() else "Activity tracking is off."
        self._paused_until = self.now() + minutes * 60
        self._open = None
        self._last_context = None
        return f"Paused activity tracking for {minutes:.0f} minutes."

    def set_enabled(self, on: bool) -> str:
        self.cfg.set("activity.enabled", bool(on))
        if on:
            self.start()
            return ("Activity tracking is ON: I note which program and window title is in front, nothing else (no screenshots, keys or page contents). "
                    "Say 'pause activity for an hour', 'forget the last 30 minutes' or 'turn off activity tracking' any time.")
        self.stop()
        return "Activity tracking is OFF. (Existing entries are kept until they expire; say 'clear my activity' to delete them.)"

    # ---- recording
    def _clean_title(self, title: str) -> str:
        if SENSITIVE_WINDOW.search(title or ""):
            return PRIVATE_TITLE
        return short(redact(title or "").replace("\n", " ").strip(), 120)

    def sample(self) -> bool:
        """Take one reading. Returns True if something was recorded."""
        if not self.enabled() or self.paused() or self.estopped():
            self._open = None
            self._last_context = None
            return False
        interval = float(self.cfg.get("activity.interval", 10))
        try:
            if self.idle and self.idle() > float(self.cfg.get("activity.idle_secs", 300)):
                self._open = None
                self._last_context = None
                return False
        except Exception:  # noqa: BLE001
            pass
        try:
            title = self.window() if self.window else ""
        except Exception:  # noqa: BLE001
            title = ""
        try:
            app = (self.app_name() if self.app_name else "") or ""
        except Exception:  # noqa: BLE001
            app = ""
        if not title and not app:
            self._open = None
            self._last_context = None
            return False
        title = self._clean_title(title)
        app = short(app, 40) or self._guess_app(title)
        now = self.now()
        context = (app, title)
        if context != self._last_context:
            self._last_context = context
            if self.on_change:
                try:
                    # Only the already-redacted window context is published. No screenshot,
                    # selection, clipboard, keystroke or page contents are collected.
                    self.on_change(app, title)
                except Exception:  # noqa: BLE001
                    pass
        if self._open:
            row = self.db.one("SELECT * FROM activity WHERE id=?", (self._open,))
            if row and row["app"] == app and row["title"] == title and now - row["end"] <= max(3 * interval, 30):
                self.db.run("UPDATE activity SET end=? WHERE id=?", (now, row["id"]))
                return True
        self._open = self.db.run("INSERT INTO activity(start,end,app,title) VALUES (?,?,?,?)", (now, now + 0.0, app, title))
        return True

    @staticmethod
    def _guess_app(title: str) -> str:
        parts = re.split(r"\s[-—–]\s", title)
        return parts[-1].strip()[:40] if len(parts) > 1 else ""

    def start(self) -> str:
        if not self.enabled():
            return "activity tracking is off"
        if self._thread and self._thread.is_alive():
            return "activity tracking is running"
        self._stop.clear()
        self.purge()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pacman-activity")
        self._thread.start()
        if self.notify:
            self.notify("👁 Activity tracking is on", "Noting the program and window title in front (no screenshots or keys). Say 'pause activity' any time.")
        return "activity tracking started"

    def _loop(self) -> None:
        every = max(2.0, float(self.cfg.get("activity.interval", 10)))
        while not self._stop.wait(every):
            try:
                self.sample()
            except Exception:  # noqa: BLE001 - recording must never crash the app
                pass

    def stop(self) -> None:
        self._stop.set()
        self._open = None
        self._last_context = None

    # ---- reading it back
    def segments(self, start: float, end: float) -> list[Segment]:
        rows = self.db.query("SELECT start,end,app,title FROM activity WHERE end>=? AND start<=? ORDER BY start", (start, end))
        out: list[Segment] = []
        for r in rows:
            seg = Segment(max(r["start"], start), min(r["end"], end), r["app"], r["title"])
            seg.end = max(seg.end, seg.start + float(self.cfg.get("activity.interval", 10)))      # a single sample still represents one interval
            if out and out[-1].app == seg.app and out[-1].title == seg.title and seg.start - out[-1].end < 90:
                out[-1].end = seg.end
            else:
                out.append(seg)
        return out

    def now_text(self) -> str:
        if not self.enabled():
            return "Activity tracking is off, so I only know what's in front right now: " + (self._live() or "nothing I can see")
        rows = self.segments(self.now() - 6 * 3600, self.now())
        if not rows or self.now() - rows[-1].end > 120:
            return "I haven't noted anything in the last couple of minutes (you may have been away, or tracking is paused)."
        last = rows[-1]
        return f"{self._label(last)} for {dur(last.secs)}."

    def _live(self) -> str:
        try:
            t = self.window() if self.window else ""
        except Exception:  # noqa: BLE001
            t = ""
        return self._clean_title(t) if t else ""

    @staticmethod
    def _label(seg: Segment) -> str:
        name = seg.app or "a window"
        return f"{name}" + (f" - {seg.title}" if seg.title and seg.title != name else "")

    def timeline(self, when: str = "today", limit: int = 25) -> str:
        a, b, label = parse_span(when, self.now())
        segs = [s for s in self.segments(a, b) if s.secs >= MIN_SEGMENT]
        if not segs:
            return self._empty(label)
        lines = [f"{time.strftime('%H:%M', time.localtime(s.start))}-{time.strftime('%H:%M', time.localtime(s.end))} {short(self._label(s), 90)} ({dur(s.secs)})"
                 for s in segs[-limit:]]
        more = f"\n(showing the last {limit} of {len(segs)})" if len(segs) > limit else ""
        return f"Timeline for {label}:\n" + "\n".join(lines) + more

    def summary(self, when: str = "today") -> str:
        a, b, label = parse_span(when, self.now())
        segs = self.segments(a, b)
        total = sum(s.secs for s in segs)
        if not segs or total < 30:
            return self._empty(label)
        by_kind: dict[str, float] = {}
        by_app: dict[str, float] = {}
        by_title: dict[str, float] = {}
        for s in segs:
            by_kind[s.kind] = by_kind.get(s.kind, 0) + s.secs
            by_app[s.app or "?"] = by_app.get(s.app or "?", 0) + s.secs
            if s.title and s.title != PRIVATE_TITLE:
                by_title[self._label(s)] = by_title.get(self._label(s), 0) + s.secs
        kinds = ", ".join(f"{k} {dur(v)}" for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1])[:5])
        apps = ", ".join(f"{k} {dur(v)}" for k, v in sorted(by_app.items(), key=lambda kv: -kv[1])[:5])
        tops = "\n".join(f"  {dur(v):>7}  {short(k, 80)}" for k, v in sorted(by_title.items(), key=lambda kv: -kv[1])[:5])
        return (f"Over {label} you were active about {dur(total)}.\nBy kind: {kinds}.\nBy program: {apps}.\nLongest windows:\n{tops}"
                if tops else f"Over {label} you were active about {dur(total)}.\nBy kind: {kinds}.\nBy program: {apps}.")

    def search(self, query: str, when: str = "") -> str:
        words = [w for w in re.findall(r"[a-z0-9_.+-]{2,}", (query or "").lower()) if w not in FILLER]
        if not words:
            return "What should I look for in your activity?"
        a, b, label = parse_span(when, self.now()) if when else (self.now() - self.cfg.get("activity.keep_days", 30) * 86400, self.now(), "the last month")
        hits = [s for s in self.segments(a, b) if all(w in f"{s.app} {s.title}".lower() for w in words)]
        if not hits:
            return f"I didn't see '{query}' in your window titles over {label}."
        total = sum(s.secs for s in hits)
        lines = [f"{time.strftime('%a %H:%M', time.localtime(s.start))} {short(self._label(s), 80)} ({dur(s.secs)})" for s in hits[-10:]]
        return f"'{query}' showed up in {len(hits)} window period(s), {dur(total)} in all, over {label}:\n" + "\n".join(lines)

    def _empty(self, label: str) -> str:
        if not self.enabled():
            return "Activity tracking is off. Say 'turn on activity tracking' and I'll start noting which program and window is in front."
        return f"I have nothing recorded for {label}."

    # ---- housekeeping
    def forget(self, minutes: float) -> int:
        self._open = None
        return self.db.run("DELETE FROM activity WHERE end>=?", (self.now() - float(minutes) * 60,))

    def clear(self) -> int:
        self._open = None
        return self.db.run("DELETE FROM activity")

    def purge(self) -> int:
        return self.db.run("DELETE FROM activity WHERE end<?", (self.now() - float(self.cfg.get("activity.keep_days", 30)) * 86400,))

    def status(self) -> str:
        n = self.db.one("SELECT COUNT(*) c, MIN(start) first FROM activity")
        state = "OFF" if not self.enabled() else "PAUSED" if self.paused() else "ON"
        extra = f", {n['c']} entries since {time.strftime('%b %d', time.localtime(n['first']))}" if n["c"] else ", nothing stored"
        return f"Activity tracking: {state}{extra}. Window titles only; private windows are blanked; stays on this PC."

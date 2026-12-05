"""Clipboard and screen history: "find that link I copied yesterday", "what was that error I saw?".

PRIVACY FIRST - this is OFF until you turn it on (history.clipboard / history.screen), and:
  * it stores TEXT ONLY (screens are OCR'd then the picture is discarded)
  * anything that looks like a secret (API keys, passwords, card numbers) is never stored
  * nothing is recorded while a password manager, banking or private-browsing window is in front
  * entries expire (history.keep_days, default 30); `history.forget` wipes the last N minutes; `history.clear` wipes all
  * it never leaves your machine
"""
from __future__ import annotations

import hashlib
import re
import threading
import time

from ..core.memory import fts_query
from ..util import redact, short

SENSITIVE_WINDOW = re.compile(r"(?i)password|passwd|keepass|bitwarden|1password|lastpass|dashlane|private browsing|incognito|inprivate|"
                              r"\bbank\b|banking|paypal|sign in|log in|login|two.?factor|2fa|authenticator|wallet|seed phrase")
ERRORISH = re.compile(r"(?i)error|exception|traceback|failed|failure|fatal|denied|not found|cannot|can't|warning|segfault|panic|refused|timed out")
MAX_CLIP = 6000
MAX_SCREEN = 6000


def luhn(digits: str) -> bool:
    nums = [int(c) for c in digits][::-1]
    return len(nums) >= 13 and sum(n if i % 2 == 0 else (n * 2 - 9 if n * 2 > 9 else n * 2) for i, n in enumerate(nums)) % 10 == 0


def looks_secret(text: str) -> bool:
    """True for things we must never keep: known key formats, lone password-like tokens, card numbers, private keys."""
    t = text.strip()
    if not t:
        return False
    if redact(t) != t:
        return True
    if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY", t) or re.search(r"(?i)(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S{6,}", t):
        return True
    for m in re.finditer(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", t):
        if luhn(re.sub(r"\D", "", m.group())):
            return True
    if " " not in t and "\n" not in t and 8 <= len(t) <= 64 and not re.match(r"(?i)^(https?://|www\.|/|~|\w+://)", t):
        classes = sum(bool(re.search(p, t)) for p in (r"[a-z]", r"[A-Z]", r"\d", r"[^\w\s]"))
        if classes >= 3 and not re.search(r"\.\w{2,5}$", t):          # mixed-class single token: probably a password
            return True
    if " " not in t and len(t) >= 32 and re.fullmatch(r"[A-Za-z0-9+/=_-]+", t):   # long opaque token
        return True
    return False


class History:
    def __init__(self, db, cfg, clip_get=None, window=None, shoot=None, ocr=None, changed=None, estopped=None, now=time.time):
        self.db, self.cfg, self.now = db, cfg, now
        self.clip_get, self.window, self.shoot, self.ocr, self.changed = clip_get, window, shoot, ocr, changed
        self.estopped = estopped or (lambda: False)
        self._last_shot: str | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        db.script("""
        CREATE TABLE IF NOT EXISTS hist(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, window TEXT, text TEXT, sha TEXT);
        CREATE INDEX IF NOT EXISTS hist_ts ON hist(ts);
        CREATE VIRTUAL TABLE IF NOT EXISTS hist_fts USING fts5(text, content='hist', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS hist_ai AFTER INSERT ON hist BEGIN INSERT INTO hist_fts(rowid, text) VALUES (new.id, new.text); END;
        CREATE TRIGGER IF NOT EXISTS hist_ad AFTER DELETE ON hist BEGIN
            INSERT INTO hist_fts(hist_fts, rowid, text) VALUES('delete', old.id, old.text); END;
        """)

    # ---- recording
    def _blocked_window(self) -> str | None:
        try:
            title = self.window() if self.window else ""
        except Exception:  # noqa: BLE001
            title = ""
        return title if title and SENSITIVE_WINDOW.search(title) else None

    def _store(self, kind: str, text: str, window: str = "") -> bool:
        sha = hashlib.sha256(text.encode()).hexdigest()
        last = self.db.one("SELECT sha FROM hist WHERE kind=? ORDER BY id DESC LIMIT 1", (kind,))
        if last and last["sha"] == sha:
            return False
        self.db.run("INSERT INTO hist(ts,kind,window,text,sha) VALUES (?,?,?,?,?)", (self.now(), kind, window[:120], text, sha))
        return True

    def record_clip(self, text: str, window: str = "") -> bool:
        text = (text or "").strip()
        if len(text) < 2 or looks_secret(text) or self._blocked_window():
            return False
        return self._store("clip", text[:MAX_CLIP], window)

    def poll_clip(self) -> bool:
        if not self.clip_get:
            return False
        try:
            text = self.clip_get(MAX_CLIP)
        except Exception:  # noqa: BLE001 - an empty clipboard or missing tool is normal
            return False
        try:
            win = self.window() if self.window else ""
        except Exception:  # noqa: BLE001
            win = ""
        return self.record_clip(text, win)

    def capture_screen(self) -> bool:
        if not (self.shoot and self.ocr) or self._blocked_window():
            return False
        try:
            win = self.window() if self.window else ""
        except Exception:  # noqa: BLE001
            win = ""
        import os
        path = self.shoot()
        try:
            if self._last_shot and self.changed and not self.changed(self._last_shot, path):
                return False
            text = self.ocr(path)
        finally:
            if self._last_shot and os.path.exists(self._last_shot) and self._last_shot != path:
                os.unlink(self._last_shot)
            self._last_shot = path
        lines = [ln for ln in text.splitlines() if len(ln.strip()) > 2 and not looks_secret(ln)]
        clean = redact("\n".join(lines)).strip()
        if len(clean) < 20:
            return False
        return self._store("screen", clean[:MAX_SCREEN], win)

    def discard_last_shot(self) -> None:
        import os
        if self._last_shot and os.path.exists(self._last_shot):
            os.unlink(self._last_shot)
        self._last_shot = None

    # ---- background watcher
    def start(self) -> str:
        want_clip, want_screen = bool(self.cfg.get("history.clipboard")), bool(self.cfg.get("history.screen"))
        if not (want_clip or want_screen):
            return "history is off"
        self._stop.clear()
        if want_clip:
            self._spawn(self._loop, self.poll_clip, float(self.cfg.get("history.clip_interval", 2.0)), "clip")
        if want_screen:
            self._spawn(self._loop, self.capture_screen, max(30.0, float(self.cfg.get("history.screen_interval", 120))), "screen")
        return "history recording: " + " + ".join(n for n, w in (("clipboard", want_clip), ("screen text", want_screen)) if w)

    def _spawn(self, target, fn, every, name):
        t = threading.Thread(target=target, args=(fn, every), daemon=True, name=f"pacman-hist-{name}")
        t.start()
        self._threads.append(t)

    def _loop(self, fn, every: float) -> None:
        while not self._stop.wait(every):
            if self.estopped() or self.cfg.get("history.paused"):
                continue
            try:
                fn()
            except Exception:  # noqa: BLE001 - recording must never crash the app
                pass

    def stop(self) -> None:
        self._stop.set()
        self.discard_last_shot()

    # ---- reading
    def search(self, query: str, kind: str = "", days: float | None = None, limit: int = 8) -> list[dict]:
        q = fts_query(query)
        if not q:
            return []
        sql = ("SELECT h.id, h.ts, h.kind, h.window, snippet(hist_fts, 0, '[', ']', ' … ', 24) AS snippet FROM hist_fts "
               "JOIN hist h ON h.id=hist_fts.rowid WHERE hist_fts MATCH ?")
        args: list = [q]
        if kind in ("clip", "screen"):
            sql += " AND h.kind=?"
            args.append(kind)
        if days:
            sql += " AND h.ts>=?"
            args.append(self.now() - days * 86400)
        sql += " ORDER BY bm25(hist_fts) LIMIT ?"
        args.append(max(1, min(int(limit), 30)))
        try:
            return self.db.query(sql, args)
        except Exception:  # noqa: BLE001
            return []

    GENERIC = {"link", "links", "url", "urls", "website", "page", "thing", "stuff", "text", "something", "address", "snippet", "error",
               "message", "command", "code", "that", "the", "one", "copied", "yesterday", "today", "earlier", "morning", "last", "week",
               "tonight", "saw", "seen", "screen", "clipboard", "before", "ago", "about", "from", "with",
               "what", "was", "were", "which", "did", "does", "you", "see", "had", "have", "has", "open", "looking", "looked", "my", "me", "on", "of", "in",
               "it", "is", "are", "to", "and", "for", "at", "show", "find", "got", "get", "those", "this", "errors"}

    def ask(self, text: str, kind: str = "", days: float | None = None, limit: int = 8) -> list[dict]:
        """Natural-language lookup: 'link I copied yesterday' -> recent URLs from the last 2 days; 'error about docker' -> screen text with 'docker'."""
        low = (text or "").lower()
        ago = re.search(r"\b(\d+|a|an|one|two|three|five|ten)\s+(second|sec|minute|min|hour|hr)s?\s+ago\b", low)
        if days is None and ago:
            n = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10}.get(ago.group(1)) or int(ago.group(1))
            unit = {"second": 1 / 60, "sec": 1 / 60, "minute": 1, "min": 1, "hour": 60, "hr": 60}[ago.group(2)]
            days = max(n * unit * 2, 5) / 1440.0          # "a minute ago" -> look at roughly the last few minutes
        if days is None:
            days = 1.0 if re.search(r"today|this morning|earlier|tonight", low) else 2.0 if "yesterday" in low else 8.0 if "last week" in low else None
        low_words = re.sub(r"\b(?:\d+|a|an|one|two|three|five|ten)\s+(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\s+ago\b", " ", low)
        words = [w for w in re.findall(r"[a-z0-9_]{2,}", low_words) if w not in self.GENERIC]
        wants_link = bool(re.search(r"\b(link|url|website|page|address)\b", low))
        wants_error = bool(re.search(r"\b(error|errors|exception|traceback|warning|failure|crash)\b", low))
        if wants_error and not words:
            cutoff = self.now() - (days or 2.0) * 86400
            hits = [r for r in self.recent(kind, 50) if r["ts"] >= cutoff and ERRORISH.search(r["snippet"] or "")]
            if hits:
                return hits[:limit]
        if not words:
            rows = self.recent(kind, 50)
            if days:
                cutoff = self.now() - days * 86400
                rows = [r for r in rows if r["ts"] >= cutoff]
            if wants_link:
                rows = [r for r in rows if re.search(r"https?://|www\.", r["snippet"])]
            return rows[:limit]
        rows = self.search(" ".join(words), kind, days, limit * 2)
        if wants_link:
            linked = [r for r in rows if re.search(r"https?://|www\.", r["snippet"])]
            rows = linked or rows
        return rows[:limit]

    def recent(self, kind: str = "", n: int = 10) -> list[dict]:
        n = max(1, min(int(n), 50))
        if kind in ("clip", "screen"):
            return self.db.query("SELECT id,ts,kind,window,substr(text,1,200) AS snippet FROM hist WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, n))
        return self.db.query("SELECT id,ts,kind,window,substr(text,1,200) AS snippet FROM hist ORDER BY id DESC LIMIT ?", (n,))

    def get(self, hid: int) -> dict | None:
        return self.db.one("SELECT * FROM hist WHERE id=?", (int(hid),))

    # ---- deleting
    def forget(self, minutes: float) -> int:
        return self.db.run("DELETE FROM hist WHERE ts>=?", (self.now() - float(minutes) * 60,))

    def clear(self) -> int:
        n = self.db.run("DELETE FROM hist")
        self.discard_last_shot()
        return n

    def purge(self, keep_days: float | None = None) -> int:
        days = float(keep_days if keep_days is not None else self.cfg.get("history.keep_days", 30))
        return self.db.run("DELETE FROM hist WHERE ts<?", (self.now() - days * 86400,))

    def stats(self) -> dict:
        rows = self.db.query("SELECT kind, COUNT(*) n, MIN(ts) first FROM hist GROUP BY kind")
        return {"clipboard_on": bool(self.cfg.get("history.clipboard")), "screen_on": bool(self.cfg.get("history.screen")),
                "counts": {r["kind"]: r["n"] for r in rows}, "oldest": min((r["first"] for r in rows), default=None)}

    @staticmethod
    def render(rows: list[dict], now: float | None = None) -> str:
        if not rows:
            return "Nothing found in your history."
        now = now or time.time()
        out = []
        for r in rows:
            age = now - r["ts"]
            when = f"{age / 60:.0f} min ago" if age < 3600 else f"{age / 3600:.0f} h ago" if age < 172800 else f"{age / 86400:.0f} days ago"
            where = f" in {short(r['window'], 40)}" if r.get("window") else ""
            out.append(f"#{r['id']} [{r['kind']}] {when}{where}: {short(r['snippet'].replace(chr(10), ' '), 200)}")
        return "\n".join(out)

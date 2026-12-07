"""Focus and study mode: a timer that keeps you honest.

    "focus for 45 minutes on my essay"   ->  starts a session
    while it runs Pakman notices (never blocks or closes anything) when the window in front looks like a distraction,
    and nudges you at most once every few minutes. When time's up it tells you, counts your flashcards that are due, and
    suggests a break. Stats show your week.

Sessions live in the database, so a restart doesn't lose the one in progress."""
from __future__ import annotations

import re
import time

DEFAULT_DISTRACTIONS = ["youtube", "reddit", "twitter", " / x", "facebook", "instagram", "tiktok", "netflix", "twitch", "9gag",
                        "discord", "steam", "hulu", "disney+", "snapchat", "pinterest"]
NUDGE_EVERY = 240          # seconds between nudges
MAX_MINUTES = 240


class Focus:
    def __init__(self, db, cfg, notify=None, window=None, cards_due=None, now=time.time):
        self.db, self.cfg, self.notify, self.window, self.cards_due, self.now = db, cfg, notify, window, cards_due, now
        self._last_nudge = 0.0
        db.script("""CREATE TABLE IF NOT EXISTS focus_sessions(id INTEGER PRIMARY KEY, label TEXT, start REAL, planned REAL,
                     end REAL, completed INTEGER DEFAULT 0, distractions INTEGER DEFAULT 0, study INTEGER DEFAULT 0);""")

    def distraction_words(self) -> list[str]:
        extra = self.cfg.get("focus.distractions", None)
        return [w.lower() for w in (extra if isinstance(extra, list) and extra else DEFAULT_DISTRACTIONS)]

    def active(self) -> dict | None:
        return self.db.one("SELECT * FROM focus_sessions WHERE end IS NULL ORDER BY id DESC LIMIT 1")

    def start(self, minutes: float = 25, label: str = "", study: bool = False) -> str:
        try:
            minutes = float(minutes)
        except (TypeError, ValueError):
            minutes = 25
        minutes = max(1, min(minutes, MAX_MINUTES))
        cur = self.active()
        if cur:
            left = max(0, (cur["start"] + cur["planned"] - self.now()) / 60)
            return f"You're already in a focus session ({left:.0f} min left{', ' + cur['label'] if cur['label'] else ''}). Say 'stop focus' to end it."
        self.db.run("INSERT INTO focus_sessions(label,start,planned,study) VALUES (?,?,?,?)", (label[:80], self.now(), minutes * 60, 1 if study else 0))
        self._last_nudge = 0.0
        what = f" on {label}" if label else ""
        return (f"Focus session started: {minutes:.0f} minutes{what}. I'll stay quiet unless you wander off to something distracting. "
                "Say 'stop focus' to end it early.")

    def stop(self, completed: bool = False) -> str:
        cur = self.active()
        if not cur:
            return "No focus session is running."
        now = self.now()
        self.db.run("UPDATE focus_sessions SET end=?, completed=? WHERE id=?", (now, 1 if completed else 0, cur["id"]))
        mins = (now - cur["start"]) / 60
        return f"Focus session ended after {mins:.0f} minutes" + (f" ({cur['distractions']} distraction nudge(s))." if cur["distractions"] else ".")

    def status(self) -> str:
        cur = self.active()
        if not cur:
            return "No focus session is running."
        left = max(0.0, (cur["start"] + cur["planned"] - self.now()) / 60)
        return (f"Focus: {left:.0f} min left" + (f" on {cur['label']}" if cur["label"] else "") +
                (f", {cur['distractions']} nudge(s) so far" if cur["distractions"] else ", no distractions so far") + ".")

    def _say(self, title: str, text: str) -> None:
        if self.notify:
            self.notify(title, text)

    def tick(self) -> str | None:
        """Called every ~30 s by the scheduler: finish the session, or nudge about a distraction. Returns what it did."""
        cur = self.active()
        if not cur:
            return None
        now = self.now()
        if now >= cur["start"] + cur["planned"]:
            self.stop(completed=True)
            msg = f"Focus session done - {cur['planned'] / 60:.0f} minutes" + (f" on {cur['label']}" if cur["label"] else "") + ". Take a 5 minute break."
            try:
                due = self.cards_due() if (self.cards_due and (cur["study"] or self.cfg.get("focus.suggest_cards", True))) else 0
            except Exception:  # noqa: BLE001
                due = 0
            if due:
                msg += f" You have {due} flashcard{'s' if due != 1 else ''} due - a good break activity."
            self._say("Focus complete", msg)
            return "done"
        try:
            title = (self.window() if self.window else "") or ""
        except Exception:  # noqa: BLE001
            title = ""
        low = title.lower()
        hit = next((w for w in self.distraction_words() if w.strip() and re.search(re.escape(w.strip()), low)), None)
        if hit and now - self._last_nudge >= NUDGE_EVERY:
            self._last_nudge = now
            self.db.run("UPDATE focus_sessions SET distractions=distractions+1 WHERE id=?", (cur["id"],))
            left = (cur["start"] + cur["planned"] - now) / 60
            self._say("Focus", f"That looks like {hit.strip()} - you're in a focus session ({left:.0f} min left).")
            return "nudged"
        return None

    def stats(self, days: float = 7) -> str:
        since = self.now() - days * 86400
        rows = self.db.query("SELECT * FROM focus_sessions WHERE start>=? AND end IS NOT NULL", (since,))
        if not rows:
            return f"No finished focus sessions in the last {days:.0f} days."
        total = sum((r["end"] - r["start"]) for r in rows) / 60
        done = sum(r["completed"] for r in rows)
        nudges = sum(r["distractions"] for r in rows)
        best = max(rows, key=lambda r: r["end"] - r["start"])
        return (f"Last {days:.0f} days: {len(rows)} sessions, {total / 60:.1f} hours focused, {done} finished the full time "
                f"({100 * done // len(rows)}%), {nudges} distraction nudge(s). Longest: {(best['end'] - best['start']) / 60:.0f} min"
                + (f" on {best['label']}" if best["label"] else "") + ".")

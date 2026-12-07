"""School helper: tracks homework and grades.

Two ways in:
 1. Canvas (most US schools/colleges): add your school's Canvas address and a personal access token (Canvas -> Account ->
    Settings -> New Access Token). The token lives in the encrypted vault. `school.sync` pulls assignments + grades.
 2. Any other portal (Google Classroom, Schoology, PowerSchool, Blackboard...): log in once yourself with
    `pacman-ai login school <url>`, then `web.session_read` lets Pakman read those pages and `school.add` records what it finds.
Pakman only READS your school accounts. Assignment text from the web is treated as untrusted data.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from ..automation.timeparse import parse_when
from ..computer import web
from ..util import short

TOKEN_NAME = "canvas_token"


class SchoolError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):          # never forward the token to another host
        return None


def clean_title(s: str, n: int = 120) -> str:
    return re.sub(r"[\x00-\x1f\x7f<>`]+", " ", str(s or "")).strip()[:n] or "(untitled)"


def parse_iso(s) -> float | None:
    if not s:
        return None
    try:
        import datetime
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class School:
    def __init__(self, db, cfg, vault, notifier=None):
        self.db, self.cfg, self.vault, self.notifier = db, cfg, vault, notifier
        db.script("""
        CREATE TABLE IF NOT EXISTS homework(id INTEGER PRIMARY KEY, source TEXT, ext_id TEXT, course TEXT, title TEXT, due REAL,
                                            url TEXT DEFAULT '', points REAL, status TEXT DEFAULT 'open', notified INTEGER DEFAULT 0,
                                            synced REAL, UNIQUE(source, ext_id));
        CREATE TABLE IF NOT EXISTS grades(course TEXT PRIMARY KEY, score REAL, grade TEXT, synced REAL);
        """)

    # ---------------------------------------------------------------- canvas
    def configured(self) -> bool:
        return bool(self.cfg.get("school.canvas_url"))

    def _get(self, url: str, token: str):
        allow_private = bool(self.cfg.get("school.allow_private", False))
        web.check_url(url, allow_private=allow_private)
        if not url.startswith("https://") and not allow_private:
            raise SchoolError("refusing to send your Canvas token over plain http - use the https:// address")
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": "pacman-ai"})
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            with opener.open(req, timeout=20) as r:
                return json.load(r), r.headers.get("Link", "")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise SchoolError("Canvas rejected the token (401) - create a new access token and store it again")
            raise SchoolError(f"Canvas error {e.code} for {urllib.parse.urlparse(url).path}")
        except urllib.error.URLError as e:
            raise SchoolError(f"couldn't reach Canvas: {e.reason}")

    def _pages(self, url: str, token: str, limit: int = 5):
        out = []
        for _ in range(limit):
            data, link = self._get(url, token)
            out += data if isinstance(data, list) else [data]
            m = re.search(r'<([^>]+)>;\s*rel="next"', link)
            if not m:
                break
            url = m.group(1)
        return out

    def sync(self) -> str:
        base = (self.cfg.get("school.canvas_url") or "").rstrip("/")
        if not base:
            raise SchoolError("Canvas isn't set up. Run: pacman-ai school setup   (or use `pacman-ai login school <url>` for other portals)")
        if self.vault is None or self.vault.locked:
            raise SchoolError("the vault is locked - unlock it so I can use your Canvas token")
        token = self.vault.get(TOKEN_NAME)
        if not token:
            raise SchoolError("no Canvas token stored. Run: pacman-ai school setup")
        now = time.time()
        courses = self._pages(f"{base}/api/v1/courses?enrollment_state=active&include[]=total_scores&per_page=50", token)
        seen, new = 0, 0
        for c in courses:
            if not isinstance(c, dict) or "id" not in c:
                continue
            cname = clean_title(c.get("name") or c.get("course_code"), 80)
            enr = (c.get("enrollments") or [{}])[0]
            if enr.get("computed_current_score") is not None:
                self.db.run("INSERT INTO grades(course,score,grade,synced) VALUES(?,?,?,?) ON CONFLICT(course) DO UPDATE SET score=?, grade=?, synced=?",
                            (cname, enr["computed_current_score"], enr.get("computed_current_grade") or "", now,
                             enr["computed_current_score"], enr.get("computed_current_grade") or "", now))
            items = self._pages(f"{base}/api/v1/courses/{c['id']}/assignments?order_by=due_at&include[]=submission&per_page=50", token)
            for a in items:
                due = parse_iso(a.get("due_at"))
                sub = a.get("submission") or {}
                submitted = bool(sub.get("submitted_at")) or sub.get("workflow_state") in ("submitted", "graded", "pending_review")
                if due is None or (not submitted and due < now - 14 * 86400):
                    continue
                ext = str(a.get("id"))
                row = self.db.one("SELECT id, status FROM homework WHERE source='canvas' AND ext_id=?", (ext,))
                status = "submitted" if submitted else ("done" if row and row["status"] == "done" else "open")
                if row:
                    self.db.run("UPDATE homework SET course=?, title=?, due=?, url=?, points=?, status=?, synced=? WHERE id=?",
                                (cname, clean_title(a.get("name")), due, str(a.get("html_url") or "")[:300], a.get("points_possible"), status, now, row["id"]))
                else:
                    self.db.run("INSERT INTO homework(source,ext_id,course,title,due,url,points,status,synced) VALUES('canvas',?,?,?,?,?,?,?,?)",
                                (ext, cname, clean_title(a.get("name")), due, str(a.get("html_url") or "")[:300], a.get("points_possible"), status, now))
                    new += 1
                seen += 1
        return f"Synced {len(courses)} course(s), {seen} assignment(s) ({new} new).\n" + self.format_open()

    # ---------------------------------------------------------------- local tracking
    def add(self, course: str, title: str, due: str = "") -> str:
        ts = None
        if due:
            p = parse_when(due)
            ts = p.first if p else None
            if p is None:
                raise ValueError("couldn't read that due date; try 'friday 5pm' or 'tomorrow at 9am'")
        ext = f"{clean_title(course, 40)}|{clean_title(title)}".lower()
        self.db.run("INSERT INTO homework(source,ext_id,course,title,due,status,synced) VALUES('manual',?,?,?,?,'open',?) "
                    "ON CONFLICT(source,ext_id) DO UPDATE SET due=excluded.due, status='open', synced=excluded.synced",
                    (ext, clean_title(course, 80), clean_title(title), ts, time.time()))
        return f"added: {clean_title(title)} ({clean_title(course, 40)})" + (f", due {time.strftime('%a %b %d %H:%M', time.localtime(ts))}" if ts else "")

    def done(self, hw_id: int) -> str:
        return "marked done" if self.db.run("UPDATE homework SET status='done' WHERE id=?", (int(hw_id),)) else "no such item"

    def open_items(self, within_hours: float | None = None) -> list[dict]:
        rows = self.db.query("SELECT * FROM homework WHERE status='open' ORDER BY (due IS NULL), due")
        if within_hours is not None:
            lim = time.time() + within_hours * 3600
            rows = [r for r in rows if r["due"] is not None and r["due"] <= lim]
        return rows

    @staticmethod
    def when_text(due: float | None, now: float | None = None) -> str:
        if due is None:
            return "no due date"
        now = now or time.time()
        d = due - now
        if d < 0:
            return f"OVERDUE since {time.strftime('%a %b %d', time.localtime(due))}"
        if d < 86400 and time.localtime(due).tm_mday == time.localtime(now).tm_mday:
            return "due today " + time.strftime("%I:%M %p", time.localtime(due)).lstrip("0")
        if d < 2 * 86400:
            return "due tomorrow " + time.strftime("%I:%M %p", time.localtime(due)).lstrip("0")
        return "due " + time.strftime("%a %b %d", time.localtime(due))

    def format_open(self, n: int = 25) -> str:
        rows = self.open_items()[:n]
        if not rows:
            return "No open homework on record. 🎉"
        return "\n".join(f"#{r['id']} [{short(r['course'], 24)}] {short(r['title'], 60)} - {self.when_text(r['due'])}" for r in rows)

    def grades_text(self) -> str:
        rows = self.db.query("SELECT * FROM grades ORDER BY course")
        return "\n".join(f"{short(r['course'], 40)}: {r['score']:.1f}% {r['grade'] or ''}".strip() for r in rows) or "No grades synced yet (run school.sync)."

    def pop_alerts(self, hours: float = 24) -> list[dict]:
        """Open items due within `hours` (or overdue) that haven't triggered a notification yet."""
        rows = [r for r in self.open_items(hours) if not r["notified"]]
        for r in rows:
            self.db.run("UPDATE homework SET notified=1 WHERE id=?", (r["id"],))
        return rows

    def briefing_line(self) -> str:
        rows = self.open_items()
        if not rows:
            return ""
        soon = self.open_items(48)
        line = f"You have {len(rows)} open assignment{'s' if len(rows) != 1 else ''}."
        if soon:
            r = soon[0]
            line += f" Most urgent: {short(r['title'], 50)} for {short(r['course'], 30)}, {self.when_text(r['due'])}."
        return line

"""Overnight research queue: "research the best budget SDR kits overnight" -> a cited report is waiting in the morning briefing.

    queue now, any time   ->   runs between `overnight.start` and `overnight.end` (default 01:00-06:00)   ->   notified + in the briefing

Rules it follows:
  * Only inside the night window, one job at a time, at most `overnight.max_per_night` jobs a night, each time-boxed to
    `overnight.minutes_per_job`. Nothing runs while the emergency stop is on.
  * It uses the same researcher as 'research X' (web search, source reliability scoring, claim-support check), so the report
    says how much of it rests on a single source. Web pages are treated as untrusted text.
  * A job that fails because the PC was offline is retried once on a later night; after that it says why it failed.
  * Pakman has to be RUNNING (and the PC awake) during the window - Settings > Start with Windows keeps it running; it cannot wake a sleeping PC.
  * Reports are saved as markdown files in Pakman's reports folder. Nothing is sent anywhere."""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from ..util import short

DEPTHS = ("quick", "normal", "deep")
MAX_QUEUE = 20
MAX_ATTEMPTS = 2


def _hhmm(text: str, default: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        m = re.match(r"^(\d{2}):(\d{2})$", default)
    return int(m.group(1)), int(m.group(2))


def _alive(pid) -> bool:
    if not pid:
        return False
    from ..compat import IS_WIN, pid_alive
    if IS_WIN:                                           # os.kill(pid, 0) would TERMINATE the process on Windows
        return pid_alive(int(pid))
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


class Overnight:
    def __init__(self, db, cfg, research, notify=None, estopped=None, now=time.time):
        self.db, self.cfg, self.research, self.notify, self.now = db, cfg, research, notify, now
        self.estopped = estopped or (lambda: False)
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        db.script("""
        CREATE TABLE IF NOT EXISTS overnight(id INTEGER PRIMARY KEY, topic TEXT, depth TEXT, status TEXT, created REAL, started REAL,
            finished REAL, path TEXT, summary TEXT, error TEXT, attempts INTEGER DEFAULT 0, pid INTEGER, briefed INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS overnight_status ON overnight(status);
        """)
        self._recover()

    def _say(self, title: str, msg: str) -> None:
        if self.notify:
            try:
                self.notify(title, msg)
            except Exception:  # noqa: BLE001
                pass

    def _recover(self) -> None:
        """A job left 'running' by a Pakman that died: put it back in the queue (another live Pakman's job is left alone)."""
        for r in self.db.query("SELECT id, pid, attempts FROM overnight WHERE status='running'"):
            if r["pid"] != os.getpid() and not _alive(r["pid"]):
                self._finish_failed(r["id"], "Pakman stopped while this was running", r["attempts"] or 0, quiet=True)

    # ---- the clock
    def window(self) -> tuple[tuple[int, int], tuple[int, int]]:
        return _hhmm(self.cfg.get("overnight.start", "01:00"), "01:00"), _hhmm(self.cfg.get("overnight.end", "06:00"), "06:00")

    def window_text(self) -> str:
        (sh, sm), (eh, em) = self.window()
        return f"{sh:02d}:{sm:02d}-{eh:02d}:{em:02d}"

    def window_start(self, now: float | None = None) -> float | None:
        """When the night window that contains `now` began, or None if it's daytime. Handles windows that cross midnight."""
        now = now or self.now()
        (sh, sm), (eh, em) = self.window()
        lt = time.localtime(now)
        mins = lt.tm_hour * 60 + lt.tm_min
        s, e = sh * 60 + sm, eh * 60 + em
        if s == e:
            return None
        inside = s <= mins < e if s < e else (mins >= s or mins < e)
        if not inside:
            return None
        day = 0 if (s < e or mins >= s) else -1
        base = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + day, sh, sm, 0, 0, 0, -1))
        return base

    def in_window(self, now: float | None = None) -> bool:
        return self.window_start(now) is not None

    # ---- the queue
    def queue(self, topic: str, depth: str = "normal") -> str:
        topic = re.sub(r"\s+", " ", (topic or "")).strip(" .,;:!?")
        depth = (depth or "normal").lower()
        if len(topic) < 3:
            raise ValueError("What should I research? e.g. 'research the best budget SDR kits overnight'")
        if depth not in DEPTHS:
            raise ValueError("depth must be quick, normal or deep")
        topic = topic[:300]
        if self.db.one("SELECT COUNT(*) c FROM overnight WHERE status='queued'")["c"] >= MAX_QUEUE:
            raise ValueError(f"The overnight queue is full ({MAX_QUEUE}). Cancel something first ('cancel overnight research N').")
        dup = self.db.one("SELECT id FROM overnight WHERE status IN ('queued','running') AND lower(topic)=lower(?)", (topic,))
        if dup:
            return f"'{short(topic, 60)}' is already in the queue (#{dup['id']})."
        rid = self.db.run("INSERT INTO overnight(topic,depth,status,created,attempts) VALUES (?,?,'queued',?,0)", (topic, depth, self.now()))
        pos = self.db.one("SELECT COUNT(*) c FROM overnight WHERE status='queued' AND id<=?", (rid,))["c"]
        when = "starting now" if self.in_window() else f"it runs {self.window_text()}"
        return (f"Queued #{rid}: '{short(topic, 70)}' ({depth}). {pos} in line; {when}. I'll tell you when the report is ready and put it in your "
                "morning briefing. (Pakman has to be running then - Settings > Start with Windows keeps it running; I can't wake a sleeping PC.)")

    def cancel(self, rid) -> str:
        row = self._row(rid)
        if row["status"] not in ("queued", "running"):
            return f"#{row['id']} is already {row['status']}."
        self.db.run("UPDATE overnight SET status='cancelled', finished=? WHERE id=?", (self.now(), row["id"]))
        return f"Cancelled #{row['id']}." + (" (It was already running; I'll throw the result away.)" if row["status"] == "running" else "")

    def _row(self, rid) -> dict:
        try:
            row = self.db.one("SELECT * FROM overnight WHERE id=?", (int(rid),))
        except (TypeError, ValueError):
            row = None
        if not row:
            raise ValueError(f"There's no overnight job #{rid}.")
        return row

    def list(self) -> str:
        rows = self.db.query("SELECT id,topic,depth,status,created,finished,error FROM overnight ORDER BY id DESC LIMIT 15")
        if not rows:
            return "Nothing queued. Say 'research <topic> overnight'."
        out = []
        for r in rows:
            when = time.strftime("%b %d %H:%M", time.localtime(r["finished"] or r["created"]))
            extra = f" - {short(r['error'], 70)}" if r["status"] == "failed" and r["error"] else ""
            out.append(f"#{r['id']} [{r['status']}] {short(r['topic'], 55)} ({r['depth']}, {when}){extra}")
        out.append(f"Night window: {self.window_text()}, up to {int(self.cfg.get('overnight.max_per_night', 3))} per night.")
        return "\n".join(out)

    def show(self, rid) -> str:
        row = self._row(rid)
        if row["status"] != "done":
            msg = f"#{row['id']} '{short(row['topic'], 60)}' is {row['status']}."
            return msg + (f" Reason: {row['error']}" if row["error"] else "")
        self.db.run("UPDATE overnight SET briefed=1 WHERE id=?", (row["id"],))
        try:
            text = Path(row["path"]).read_text(errors="replace", encoding="utf-8")
        except OSError:
            return f"The report for #{row['id']} was moved or deleted ({row['path']})."
        head = text if len(text) < 2400 else text[:2400] + "\n…"
        return f"{head}\n\nFull report: {row['path']}"

    # ---- running
    def tick(self) -> str | None:
        """Scheduler hook (every ~15 min): time-box a running job, or start the next one if it's night and there's room."""
        now = self.now()
        running = self.db.one("SELECT * FROM overnight WHERE status='running' ORDER BY id LIMIT 1")
        if running:
            limit = float(self.cfg.get("overnight.minutes_per_job", 25)) * 60
            if now - (running["started"] or now) > limit:
                self._finish_failed(running["id"], f"took longer than {limit / 60:.0f} minutes", running["attempts"] or 0, requeue=False)
                return "timeout"
            return None
        if self.estopped():
            return None
        ws = self.window_start(now)
        if ws is None:
            return None
        used = self.db.one("SELECT COUNT(*) c FROM overnight WHERE started>=?", (ws,))["c"]
        if used >= int(self.cfg.get("overnight.max_per_night", 3)):
            return None
        return self._start_next()

    def run_now(self, rid=None) -> str:
        """Start a queued job right now, outside the night window (you asked for it)."""
        if self.estopped():
            return "Emergency stop is on."
        if self.db.one("SELECT 1 x FROM overnight WHERE status='running'"):
            return "A research job is already running."
        if rid is not None and str(rid).strip():
            row = self._row(rid)
            if row["status"] != "queued":
                return f"#{row['id']} is {row['status']}, not queued."
            started = self._start(row)
        else:
            started = self._start_next()
        return f"Started #{started}. I'll tell you when it's done." if started else "Nothing is queued."

    def _start_next(self):
        row = self.db.one("SELECT * FROM overnight WHERE status='queued' ORDER BY id LIMIT 1")
        return self._start(row) if row else None

    def _start(self, row: dict):
        with self._lock:
            n = self.db.run("UPDATE overnight SET status='running', started=?, pid=?, attempts=COALESCE(attempts,0)+1, error=NULL WHERE id=? AND status='queued'",
                            (self.now(), os.getpid(), row["id"]))
            if not n:
                return None
        t = threading.Thread(target=self._work, args=(row["id"], row["topic"], row["depth"]), daemon=True, name=f"pacman-overnight-{row['id']}")
        t.start()
        self._threads.append(t)
        return row["id"]

    def _work(self, rid: int, topic: str, depth: str) -> None:
        try:
            text, path = self.research.run(topic, depth)
        except Exception as e:  # noqa: BLE001 - a bad night must not crash the app
            from ..core.friendly import explain
            self._finish_failed(rid, explain(e, "researching").hint()[:300], self._attempts(rid))
            return
        cur = self.db.one("SELECT status FROM overnight WHERE id=?", (rid,))
        if not cur or cur["status"] == "cancelled":
            return                                                   # cancelled while running: discard
        if not path:                                                 # no usable sources: usually the PC was offline
            self._finish_failed(rid, short(text, 240), self._attempts(rid))
            return
        summary = re.sub(r"\s+", " ", text.split("\n\nSources checked:")[0]).strip()
        late = cur["status"] == "failed"
        self.db.run("UPDATE overnight SET status='done', finished=?, path=?, summary=?, error=NULL, pid=NULL WHERE id=?", (self.now(), path, summary[:1500], rid))
        self._say("🌙 Overnight research ready", f"'{short(topic, 60)}' - say 'show overnight report {rid}'.")
        if late:
            self.db.run("UPDATE overnight SET error='(finished after the time limit)' WHERE id=?", (rid,))

    def _attempts(self, rid: int) -> int:
        r = self.db.one("SELECT attempts FROM overnight WHERE id=?", (rid,))
        return (r["attempts"] if r else 0) or 0

    def _finish_failed(self, rid: int, why: str, attempts: int, requeue: bool = True, quiet: bool = False) -> None:
        cur = self.db.one("SELECT status, topic FROM overnight WHERE id=?", (rid,))
        if not cur or cur["status"] == "cancelled":
            return
        if requeue and attempts < MAX_ATTEMPTS:
            self.db.run("UPDATE overnight SET status='queued', error=?, pid=NULL WHERE id=?", (f"will retry: {why}", rid))
            return
        self.db.run("UPDATE overnight SET status='failed', finished=?, error=?, pid=NULL WHERE id=?", (self.now(), why[:300], rid))
        if not quiet:
            self._say("Overnight research failed", f"'{short(cur['topic'], 50)}': {short(why, 120)}")

    # ---- the morning briefing
    def for_briefing(self, mark: bool = True) -> list[dict]:
        """Reports finished since the last briefing (each is mentioned once)."""
        rows = self.db.query("SELECT id,topic,summary FROM overnight WHERE status='done' AND briefed=0 ORDER BY id")
        if rows and mark:
            self.db.run("UPDATE overnight SET briefed=1 WHERE status='done' AND briefed=0")
        return rows

"""Scheduler and reminders. Jobs live in SQLite so they survive restarts.

kinds:  reminder (notify you) | prompt (Pakman carries out a request in the background) | command (shell)
specs:  at:<epoch> | every:<seconds> | daily:HH:MM | weekdays:HH:MM | weekly:<0-6>:HH:MM
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from .timeparse import parse_when


def _at_today(hhmm: str, now: dt.datetime) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def next_after(spec: str, after: float) -> float | None:
    """Next firing strictly after `after` (epoch); None for a finished one-off."""
    kind, _, rest = spec.partition(":")
    now = dt.datetime.fromtimestamp(after)
    if kind == "at":
        t = float(rest)
        return t if t > after else None
    if kind == "every":
        return after + max(1.0, float(rest))
    if kind == "daily":
        t = _at_today(rest, now)
        return (t if t > now else t + dt.timedelta(days=1)).timestamp()
    if kind == "weekdays":                               # Monday to Friday only
        t = _at_today(rest, now)
        if t <= now:
            t += dt.timedelta(days=1)
        while t.weekday() >= 5:
            t += dt.timedelta(days=1)
        return t.timestamp()
    if kind == "weekly":
        dow, hhmm = rest.split(":", 1)
        t = _at_today(hhmm, now) + dt.timedelta(days=(int(dow) - now.weekday()) % 7)
        return (t if t > now else t + dt.timedelta(days=7)).timestamp()
    raise ValueError(f"bad schedule spec '{spec}'")


def first_run(spec: str, now: float) -> float:
    kind = spec.split(":", 1)[0]
    if kind == "at":
        return float(spec.split(":", 1)[1])
    if kind == "every":
        return now + float(spec.split(":", 1)[1])
    return next_after(spec, now)


class Scheduler:
    def __init__(self, db, bus, audit):
        self.db, self.bus, self.audit = db, bus, audit
        self.handlers: dict = {}
        self._lock = threading.Lock()
        db.script("""CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, spec TEXT, payload TEXT,
            next_run REAL, last_run REAL, enabled INTEGER DEFAULT 1, created REAL, runs INTEGER DEFAULT 0, last_status TEXT DEFAULT '');""")

    def add(self, name: str, kind: str, spec: str, payload: dict | None = None) -> int:
        now = time.time()
        nxt = first_run(spec, now)
        jid = self.db.run("INSERT INTO jobs(name,kind,spec,payload,next_run,created) VALUES (?,?,?,?,?,?)",
                          (name[:120], kind, spec, json.dumps(payload or {}), nxt, now))
        self.audit.log("job_added", id=jid, kind=kind, spec=spec, name=name[:80])
        return jid

    def add_natural(self, when_text: str, kind: str, payload: dict, name: str | None = None) -> tuple[int, str, str]:
        """Returns (job id, human schedule description, leftover text)."""
        parsed = parse_when(when_text)
        if not parsed:
            raise ValueError("I couldn't understand that time. Try 'in 10 minutes', 'at 5pm', 'tomorrow at 9am' or 'every day at 8:00'.")
        jid = self.add(name or parsed.rest or kind, kind, parsed.spec, payload)
        return jid, parsed.label, parsed.rest

    def list(self, include_disabled: bool = False) -> list[dict]:
        sql = "SELECT * FROM jobs " + ("" if include_disabled else "WHERE enabled=1 ") + "ORDER BY next_run"
        rows = self.db.query(sql)
        for r in rows:
            r["payload"] = json.loads(r["payload"] or "{}")
        return rows

    def remove(self, job_id: int) -> bool:
        return self.db.run("DELETE FROM jobs WHERE id=?", (job_id,)) > 0

    def tick(self, now: float | None = None) -> int:
        now = now or time.time()
        with self._lock:
            due = self.db.query("SELECT * FROM jobs WHERE enabled=1 AND next_run<=?", (now,))
        fired = 0
        for job in due:
            job["payload"] = json.loads(job["payload"] or "{}")
            late = now - job["next_run"]
            status = "ok"
            if job["spec"].startswith("at:") and late > 86400:
                status = "missed (more than a day late)"
            else:
                handler = self.handlers.get(job["kind"])
                try:
                    if handler:
                        handler(job)
                        fired += 1
                    else:
                        status = f"no handler for '{job['kind']}'"
                except Exception as e:  # a failing job must not stop the others
                    status = f"error: {type(e).__name__}: {e}"
            nxt = next_after(job["spec"], now)
            if nxt is None:
                self.db.run("UPDATE jobs SET enabled=0, last_run=?, runs=runs+1, last_status=? WHERE id=?", (now, status, job["id"]))
            else:
                self.db.run("UPDATE jobs SET next_run=?, last_run=?, runs=runs+1, last_status=? WHERE id=?", (nxt, now, status, job["id"]))
            # housekeeping that runs every few seconds would flood the audit log (and the disk: every entry is fsynced);
            # its runs are still counted in the jobs table. Failures and your own jobs are always logged.
            if status != "ok" or job["kind"] in ("prompt", "command", "reminder") or nxt is None or nxt - now >= 300:
                self.audit.log("job_fired", id=job["id"], kind=job["kind"], status=status)
        return fired


class Reminders:
    def __init__(self, scheduler: Scheduler):
        self.scheduler = scheduler

    def add(self, when: str, text: str = "") -> str:
        jid, label, rest = self.scheduler.add_natural(when, "reminder", {}, name=None)
        body = (text or rest or "Reminder").strip()
        self.scheduler.db.run("UPDATE jobs SET payload=?, name=? WHERE id=?", (json.dumps({"text": body}), body[:120], jid))
        return f"Reminder #{jid} set ({label}): {body}"

    def list(self) -> str:
        rows = [r for r in self.scheduler.list() if r["kind"] == "reminder"]
        if not rows:
            return "No active reminders."
        return "\n".join(f"#{r['id']}  {time.strftime('%a %b %d %H:%M', time.localtime(r['next_run']))}  "
                         f"{'(repeats) ' if not r['spec'].startswith('at:') else ''}{r['payload'].get('text', r['name'])}" for r in rows)

    def cancel(self, job_id: int) -> str:
        return f"Reminder #{job_id} cancelled." if self.scheduler.remove(job_id) else f"No reminder #{job_id}."

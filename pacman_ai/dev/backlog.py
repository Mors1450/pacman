"""Coding backlog (blueprint 194/195): work items per project with a priority, acceptance criteria and dependencies.

An item starts PROPOSED. Only the user approves it (backlog.approve asks, and no specialist may call it). The worker takes the
next APPROVED item whose dependencies are done, gives it to the code agent (sandboxed tests, undoable change set), and records
what happened. Nothing here writes code by itself: `work_next` runs only when it is called, and the code agent's own approvals
still apply.
"""
from __future__ import annotations

import json
import time

STATUSES = ("proposed", "approved", "in_progress", "done", "failed", "dropped")


class Backlog:
    def __init__(self, db):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS dev_backlog(id INTEGER PRIMARY KEY, project TEXT, title TEXT, criteria TEXT DEFAULT '',
            priority INTEGER DEFAULT 3, depends TEXT DEFAULT '[]', status TEXT DEFAULT 'proposed', result TEXT DEFAULT '',
            created REAL, updated REAL);
        """)

    def add(self, project: str, title: str, criteria: str = "", priority: int = 3, depends=()) -> int:
        title = str(title or "").strip()
        if not title:
            raise ValueError("say what the work item is")
        deps = sorted({int(d) for d in (depends or ())})
        for d in deps:
            if not self.get(d):
                raise ValueError(f"item #{d} doesn't exist, so nothing can wait for it")
        now = time.time()
        return self.db.run("INSERT INTO dev_backlog(project,title,criteria,priority,depends,created,updated) VALUES (?,?,?,?,?,?,?)",
                           (str(project), title[:300], str(criteria or "")[:2000], max(1, min(5, int(priority))), json.dumps(deps), now, now))

    def get(self, item_id: int) -> dict | None:
        row = self.db.one("SELECT * FROM dev_backlog WHERE id=?", (int(item_id),))
        if row:
            row = dict(row, depends=json.loads(row["depends"] or "[]"))
        return row

    def items(self, project: str | None = None, open_only: bool = True) -> list[dict]:
        sql, params = "SELECT * FROM dev_backlog WHERE 1=1", []
        if project:
            sql += " AND project=?"
            params.append(str(project))
        if open_only:
            sql += " AND status IN ('proposed','approved','in_progress','failed')"
        rows = self.db.query(sql + " ORDER BY priority ASC, id ASC", params)
        return [dict(r, depends=json.loads(r["depends"] or "[]")) for r in rows]

    def set_status(self, item_id: int, status: str, result: str | None = None) -> bool:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        sets, vals = "status=?, updated=?", [status, time.time()]
        if result is not None:
            sets += ", result=?"
            vals.append(str(result)[:4000])
        return self.db.run(f"UPDATE dev_backlog SET {sets} WHERE id=?", (*vals, int(item_id))) > 0

    def blocked_by(self, item: dict) -> list[int]:
        return [d for d in item["depends"] if (self.get(d) or {}).get("status") != "done"]

    def next_ready(self, project: str | None = None) -> dict | None:
        """Highest-priority APPROVED item whose dependencies are all done."""
        for it in self.items(project):
            if it["status"] == "approved" and not self.blocked_by(it):
                return it
        return None

    def describe(self, project: str | None = None) -> str:
        rows = self.items(project)
        if not rows:
            return "The backlog is empty." if not project else f"Nothing open in the backlog for {project}."
        out = []
        for it in rows:
            wait = self.blocked_by(it)
            line = f"#{it['id']} [{it['status']}] P{it['priority']} {it['title']}"
            if wait:
                line += f"  (waits for #{', #'.join(map(str, wait))})"
            if it["criteria"]:
                line += f"\n    done when: {it['criteria'][:200]}"
            out.append(line)
        ready = self.next_ready(project)
        out.append(f"Next ready: #{ready['id']} {ready['title']}" if ready else
                   "Nothing is ready to work on - approve an item first (backlog.approve), or finish what the others wait for.")
        return "\n".join(out)

    def work_next(self, code_agent, path_for, project: str | None = None) -> str:
        """Run the next ready item through the code agent. `path_for(project) -> folder`."""
        it = self.next_ready(project)
        if not it:
            return self.describe(project)
        self.set_status(it["id"], "in_progress")
        spec = it["title"] + (f"\nAcceptance criteria (the tests must check these): {it['criteria']}" if it["criteria"] else "")
        try:
            out = code_agent.run(spec, path_for(it["project"]), None, 5, "python")
        except Exception as e:  # noqa: BLE001 - recorded on the item and reported; the item can be approved again
            self.set_status(it["id"], "failed", f"{type(e).__name__}: {e}")
            raise
        ok = str(out).startswith("Built it")
        self.set_status(it["id"], "done" if ok else "failed", out)
        return f"Backlog #{it['id']} ({it['title']}): " + ("done - tests pass.\n" if ok else "not done - tests still fail.\n") + str(out)

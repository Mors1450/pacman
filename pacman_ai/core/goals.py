"""Goal manager: long-running goals with sub-goals, priority, due dates and progress notes."""
from __future__ import annotations

import time


class GoalManager:
    STATUSES = ("active", "done", "paused", "dropped")

    def __init__(self, db):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS goals(id INTEGER PRIMARY KEY, parent_id INTEGER, title TEXT, status TEXT DEFAULT 'active',
            priority INTEGER DEFAULT 3, due REAL, notes TEXT DEFAULT '', created REAL, updated REAL);
        """)

    def add(self, title: str, priority: int = 3, due: float | None = None, parent_id: int | None = None,
            notes: str = "") -> int:
        now = time.time()
        return self.db.run("INSERT INTO goals(parent_id,title,priority,due,notes,created,updated) VALUES (?,?,?,?,?,?,?)",
                           (parent_id, title.strip(), max(1, min(5, int(priority))), due, notes, now, now))

    def get(self, goal_id: int) -> dict | None:
        return self.db.one("SELECT * FROM goals WHERE id=?", (goal_id,))

    def list(self, status: str | None = "active", parent_id: int | None = None, all_levels: bool = True) -> list[dict]:
        sql, params = "SELECT * FROM goals WHERE 1=1", []
        if status:
            sql += " AND status=?"
            params.append(status)
        if not all_levels:
            sql += " AND parent_id IS ?"
            params.append(parent_id)
        sql += " ORDER BY priority ASC, COALESCE(due, 9e18) ASC, id ASC"
        return self.db.query(sql, params)

    def update(self, goal_id: int, **fields) -> bool:
        allowed = {"title", "status", "priority", "due", "notes"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "status" in sets and sets["status"] not in self.STATUSES:
            raise ValueError(f"status must be one of {self.STATUSES}")
        if not sets:
            return False
        sets["updated"] = time.time()
        cols = ", ".join(f"{k}=?" for k in sets)
        return self.db.run(f"UPDATE goals SET {cols} WHERE id=?", (*sets.values(), goal_id)) > 0

    def note(self, goal_id: int, text: str) -> bool:
        g = self.get(goal_id)
        if not g:
            return False
        stamp = time.strftime("%Y-%m-%d %H:%M")
        return self.update(goal_id, notes=(g["notes"] + f"\n[{stamp}] {text}").strip())

    def done(self, goal_id: int) -> bool:
        ok = self.update(goal_id, status="done")
        # a parent completes automatically when its last open sub-goal finishes
        g = self.get(goal_id)
        if ok and g and g["parent_id"]:
            open_kids = self.db.one("SELECT COUNT(*) AS n FROM goals WHERE parent_id=? AND status='active'", (g["parent_id"],))
            if open_kids and open_kids["n"] == 0:
                self.update(g["parent_id"], status="done")
        return ok

    def progress(self, goal_id: int) -> tuple[int, int]:
        rows = self.db.query("SELECT status FROM goals WHERE parent_id=?", (goal_id,))
        return sum(1 for r in rows if r["status"] == "done"), len(rows)

    def summary(self, limit: int = 6) -> str:
        rows = self.list("active")[:limit]
        if not rows:
            return ""
        lines = []
        for g in rows:
            d, n = self.progress(g["id"])
            due = f" due {time.strftime('%b %d', time.localtime(g['due']))}" if g["due"] else ""
            prog = f" ({d}/{n} steps)" if n else ""
            indent = "  " if g["parent_id"] else ""
            lines.append(f"{indent}#{g['id']} [P{g['priority']}] {g['title']}{prog}{due}")
        return "\n".join(lines)

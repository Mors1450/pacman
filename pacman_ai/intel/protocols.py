"""Protocols: your own named routines. "Movie night protocol" = a list of plain-English steps PacMan carries out in order.
    protocol.save name="movie night" steps="set volume to 30; open vlc; lock notifications"
    "run the movie night protocol"   (voice or text, or schedule it: 'every day at 7am run the morning protocol')
Every step is run like any other request, so the Guardian still checks and (when needed) asks about each one. A protocol stops at the
first step that fails, is denied, or when the emergency stop is pressed."""
from __future__ import annotations

import json
import re
import time

from ..util import short


def split_steps(text: str) -> list[str]:
    parts = [p.strip(" .") for p in re.split(r"\s*(?:;|\n|\bthen\b)\s*", text) if p.strip(" .")]
    return [short(p, 200) for p in parts][:15]


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", name.lower()).strip()[:40]


class Protocols:
    def __init__(self, db, ask, estopped):
        self.db, self.ask, self.estopped = db, ask, estopped
        db.script("CREATE TABLE IF NOT EXISTS protocols(name TEXT PRIMARY KEY, steps TEXT, created REAL, runs INTEGER DEFAULT 0, last_run REAL);")

    def save(self, name: str, steps: str) -> str:
        n = norm(name)
        lst = split_steps(steps)
        if not n or not lst:
            raise ValueError("give the protocol a name and at least one step (separate steps with ';')")
        self.db.run("INSERT INTO protocols(name,steps,created) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET steps=?", (n, json.dumps(lst), time.time(), json.dumps(lst)))
        return f"protocol '{n}' saved ({len(lst)} steps). Say: run the {n} protocol"

    def get(self, name: str) -> dict | None:
        n = norm(name)
        row = self.db.one("SELECT * FROM protocols WHERE name=?", (n,))
        if row:
            return row
        like = self.db.query("SELECT * FROM protocols WHERE name LIKE ? OR ? LIKE '%' || name || '%' ORDER BY length(name) DESC", (f"%{n}%", n))
        return like[0] if like else None

    def list(self) -> str:
        rows = self.db.query("SELECT * FROM protocols ORDER BY name")
        return "\n".join(f"{r['name']}  ({len(json.loads(r['steps']))} steps, run {r['runs']}x): " + " > ".join(json.loads(r['steps'])) for r in rows) or \
            "No protocols yet. Create one: protocol.save name=... steps='step one; step two'"

    def delete(self, name: str) -> str:
        return "deleted" if self.db.run("DELETE FROM protocols WHERE name=?", (norm(name),)) else "no such protocol"

    def run(self, name: str, approver=None) -> str:
        row = self.get(name)
        if not row:
            raise ValueError(f"no protocol called '{name}'. Yours: " + (", ".join(r["name"] for r in self.db.query("SELECT name FROM protocols")) or "none yet"))
        steps = json.loads(row["steps"])
        report = []
        for i, step in enumerate(steps, 1):
            if self.estopped():
                report.append(f"{i}. STOPPED (emergency stop)")
                break
            res = self.ask(step, approver)
            good = bool(res.ok) and all(st.get("ok") for st in res.steps)      # a denied/failed tool call is a failed step
            report.append(f"{i}. {step} -> {'done' if good else 'FAILED'}: {short(res.answer, 100)}")
            if not good:
                report.append("Protocol halted at the failed step.")
                break
        else:
            self.db.run("UPDATE protocols SET runs=runs+1, last_run=? WHERE name=?", (time.time(), row["name"]))
        return f"Protocol '{row['name']}':\n" + "\n".join(report)

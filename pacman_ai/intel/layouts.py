"""Layout memory: where things were on screen in each app, so the screen agent starts with hints instead of from scratch.

Stores, per app, the label of something PacMan clicked successfully and where (as a fraction of the screen, so it survives a
resolution change). Labels come from the accessibility tree or from the model's own reason. Only app/label/position are stored,
never text that was typed or page content. Hints are advice, not commands: the agent still looks at the screen."""
from __future__ import annotations

import re
import time


def app_key(title: str) -> str:
    t = (title or "").strip().lower()
    if not t:
        return ""
    t = re.split(r"\s[—–-]\s", t)[-1]                      # "Inbox - Mozilla Firefox" -> "mozilla firefox"
    return re.sub(r"[^a-z0-9 ._+]", "", t)[:40].strip()


def clean_label(label: str) -> str:
    lab = re.sub(r"[^a-z0-9 ]", "", (label or "").lower()).strip()
    return lab[:40] if 2 <= len(lab) <= 40 and len(lab.split()) <= 5 else ""


class Layouts:
    def __init__(self, db):
        self.db = db
        db.script("""CREATE TABLE IF NOT EXISTS ui_layouts(app TEXT, label TEXT, fx REAL, fy REAL, n INTEGER DEFAULT 1, last REAL,
                     PRIMARY KEY(app,label));""")

    def remember(self, title: str, label: str, x: int, y: int, screen: tuple[int, int]) -> bool:
        app, lab = app_key(title), clean_label(label)
        if not app or not lab or not screen[0] or not screen[1]:
            return False
        fx, fy = round(x / screen[0], 3), round(y / screen[1], 3)
        row = self.db.one("SELECT * FROM ui_layouts WHERE app=? AND label=?", (app, lab))
        if row:
            n = row["n"] + 1
            self.db.run("UPDATE ui_layouts SET fx=?, fy=?, n=?, last=? WHERE app=? AND label=?",
                        ((row["fx"] * row["n"] + fx) / n, (row["fy"] * row["n"] + fy) / n, n, time.time(), app, lab))
        else:
            self.db.run("INSERT INTO ui_layouts VALUES (?,?,?,?,1,?)", (app, lab, fx, fy, time.time()))
        self.db.run("DELETE FROM ui_layouts WHERE last<?", (time.time() - 180 * 86400,))
        return True

    def hints(self, title: str, screen: tuple[int, int], n: int = 6) -> str:
        app = app_key(title)
        if not app:
            return ""
        rows = self.db.query("SELECT * FROM ui_layouts WHERE app=? ORDER BY n DESC, last DESC LIMIT ?", (app, n))
        if not rows:
            return ""
        return "Earlier in this app (positions may have moved; verify on screen): " + "; ".join(
            f"'{r['label']}' near ({int(r['fx'] * screen[0])},{int(r['fy'] * screen[1])})" for r in rows)

    def clear(self) -> None:
        self.db.run("DELETE FROM ui_layouts")

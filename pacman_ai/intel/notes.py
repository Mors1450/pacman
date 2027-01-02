"""Notes: quick notes and research notes, kept in your database AND as plain markdown files you can open anywhere (%APPDATA%\\PacMan\\notes)."""
from __future__ import annotations

import re
import time

from .. import paths


def slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:50] or "note"


class Notes:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, title TEXT, body TEXT, tags TEXT, source TEXT, created REAL, updated REAL, path TEXT);")
        cols = {r["name"] for r in db.query("PRAGMA table_info(notes)")}
        if "pinned" not in cols:                                   # blueprint 325: pin notes to the top (migrated in place)
            db.run("ALTER TABLE notes ADD COLUMN pinned INTEGER DEFAULT 0")

    def _write(self, nid: int, title: str, body: str, tags: str) -> str:
        d = paths.sub("notes")
        p = d / f"{nid:04d}-{slug(title)}.md"
        for old in d.glob(f"{nid:04d}-*.md"):
            if old != p:
                old.unlink()
        p.write_text(f"# {title}\n\n" + (f"Tags: {tags}\n\n" if tags else "") + body + "\n", encoding="utf-8")
        return str(p)

    def add(self, body: str, title: str = "", tags: str = "", source: str = "you") -> str:
        body = body.strip()
        if not body:
            raise ValueError("the note is empty")
        title = (title.strip() or body.split("\n")[0])[:80]
        now = time.time()
        nid = self.db.run("INSERT INTO notes(title,body,tags,source,created,updated) VALUES(?,?,?,?,?,?)", (title, body, tags[:100], source, now, now))
        path = self._write(nid, title, body, tags)
        self.db.run("UPDATE notes SET path=? WHERE id=?", (path, nid))
        return f"Saved note #{nid}: {title}\n{path}"

    def append(self, nid: int, text: str) -> str:
        r = self.db.one("SELECT * FROM notes WHERE id=?", (int(nid),))
        if not r:
            raise ValueError("no such note")
        body = r["body"] + "\n" + text.strip()
        self.db.run("UPDATE notes SET body=?, updated=? WHERE id=?", (body, time.time(), r["id"]))
        self._write(r["id"], r["title"], body, r["tags"] or "")
        return f"added to note #{nid}"

    def list(self, n: int = 15) -> str:
        rows = self.db.query("SELECT id,title,tags,source,created,pinned FROM notes ORDER BY pinned DESC, updated DESC LIMIT ?", (int(n),))
        return "\n".join(("📌 " if r["pinned"] else "") + f"#{r['id']}  {time.strftime('%b %d', time.localtime(r['created']))}  {r['title']}"
                         + (f"  [{r['tags']}]" if r["tags"] else "") for r in rows) or "No notes yet. Say: 'take a note: ...'"

    def pin(self, nid: int, on: bool = True) -> str:
        r = self.db.one("SELECT id, title FROM notes WHERE id=?", (int(nid),))
        if not r:
            raise ValueError("no such note")
        self.db.run("UPDATE notes SET pinned=? WHERE id=?", (1 if on else 0, r["id"]))
        return f"{'Pinned' if on else 'Unpinned'} note #{r['id']}: {r['title']}" + (" (it stays at the top of your notes)" if on else "")

    def search(self, q: str, n: int = 8) -> str:
        like = f"%{q.strip()}%"
        rows = self.db.query("SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? OR tags LIKE ? ORDER BY pinned DESC, updated DESC LIMIT ?", (like, like, like, int(n)))
        return "\n".join(f"#{r['id']}  {r['title']}\n     {r['body'][:140].replace(chr(10), ' ')}" for r in rows) or f"No notes matching '{q}'."

    def show(self, nid: int) -> str:
        r = self.db.one("SELECT * FROM notes WHERE id=?", (int(nid),))
        return f"#{r['id']} {r['title']}\n{r['body']}\n(file: {r['path']})" if r else "no such note"

    def delete(self, nid: int) -> str:
        r = self.db.one("SELECT path FROM notes WHERE id=?", (int(nid),))
        if not r:
            return "no such note"
        self.db.run("DELETE FROM notes WHERE id=?", (int(nid),))
        try:
            import os
            os.replace(r["path"], str(paths.sub("trash") / (os.path.basename(r["path"]))))      # recoverable
        except OSError:
            pass
        return f"deleted note #{nid} (file kept in Pakman's trash)"

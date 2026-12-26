"""SQLite inspection and migration preview (blueprint 605) on REAL temporary databases; the original is never written."""
import hashlib
import sqlite3
from pathlib import Path

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.dev import dbinspect as D


class Db(PMCase):
    def make(self):
        p = Path(self.home) / "app.db"
        con = sqlite3.connect(p)
        con.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, name TEXT NOT NULL); INSERT INTO users(name) VALUES ('a'),('b');"
                          "CREATE TABLE logs(id INTEGER PRIMARY KEY, msg TEXT); INSERT INTO logs(msg) VALUES ('x');"
                          "CREATE INDEX users_name ON users(name); CREATE VIEW v AS SELECT name FROM users;")
        con.close()
        return p

    def test_inspect_read_only(self):
        p = self.make()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        out = D.inspect(p)
        self.assertIn("table users - 2 row(s): id INTEGER PK, name TEXT NOT NULL; indexes: users_name", out)
        self.assertIn("view v - 2 row(s)", out)
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), h)
        (Path(self.home) / "notes.db").write_text("not a database", encoding="utf-8")
        with self.assertRaises(ValueError):
            D.inspect(Path(self.home) / "notes.db")

    def test_preview_changes_on_a_copy(self):
        p = self.make()
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        sql = Path(self.home) / "m1.sql"
        sql.write_text("ALTER TABLE users ADD COLUMN email TEXT; CREATE TABLE tags(id INTEGER PRIMARY KEY); DROP TABLE logs;"
                       " INSERT INTO users(name) VALUES ('c');", encoding="utf-8")
        out = D.preview(p, sql)
        self.assertIn("+ new table tags (id)", out)
        self.assertIn("- DROPPED table logs (1 row(s) would be lost)", out)
        self.assertIn("~ users: new column email TEXT", out)
        self.assertIn("~ users: rows 2 -> 3", out)
        self.assertIn("Destructive", out)
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), h)              # original untouched
        bad = Path(self.home) / "bad.sql"
        bad.write_text("ALTER TABLE nope ADD COLUMN x;", encoding="utf-8")
        self.assertIn("FAILED - no such table: nope", D.preview(p, bad))

    def test_phrases(self):
        self.assertEqual(offline.intent("inspect app.db"), {"tool": "db.inspect", "args": {"path": "app.db"}})
        self.assertEqual(offline.intent("preview migration m1.sql on app.db"), {"tool": "db.preview_migration", "args": {"sql": "m1.sql", "path": "app.db"}})

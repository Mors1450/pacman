"""One shared SQLite database (WAL mode) used by memory, goals, scheduler, etc."""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from . import paths


class Database:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path) if path else str(paths.file("pacman.db"))
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            try:                                   # the database holds memory, notes and mail snippets: owner only
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def run(self, sql: str, params: tuple | list = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, params)
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    def changed(self, sql: str, params: tuple | list = ()) -> int:
        """Rows actually inserted/updated/deleted (0 when INSERT OR IGNORE skipped the row; run() returns a stale rowid there)."""
        with self._lock:
            return self.conn.execute(sql, params).rowcount

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def script(self, sql: str) -> None:
        with self._lock:
            self.conn.executescript(sql)

    def close(self) -> None:
        with self._lock:
            self.conn.close()

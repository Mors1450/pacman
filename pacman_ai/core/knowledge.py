"""Knowledge base: ingest your own notes/docs/code into a searchable local index (FTS5)."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .memory import fts_query
from ..winapp import cloudfiles

TEXT_EXT = {".txt", ".md", ".rst", ".py", ".js", ".ts", ".sh", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
            ".conf", ".csv", ".log", ".html", ".htm", ".c", ".h", ".cpp", ".go", ".rs", ".java", ".sql", ".tex"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "dist", "build"}
MAX_FILE = 2 * 1024 * 1024


def chunk_text(text: str, size: int = 900) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size * 1.5:                       # split giant paragraphs
            chunks.append(p[:size])
            p = p[size:]
        if len(cur) + len(p) + 2 > size and cur:
            chunks.append(cur)
            cur = ""
        cur = f"{cur}\n\n{p}".strip()
    if cur:
        chunks.append(cur)
    return chunks


class KnowledgeBase:
    def __init__(self, db):
        self.db = db
        db.script("""
        CREATE TABLE IF NOT EXISTS kb_chunks(id INTEGER PRIMARY KEY, source TEXT, idx INTEGER, text TEXT, ts REAL);
        CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(text, content='kb_chunks', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS kb_ai AFTER INSERT ON kb_chunks BEGIN
            INSERT INTO kb_fts(rowid, text) VALUES (new.id, new.text); END;
        CREATE TRIGGER IF NOT EXISTS kb_ad AFTER DELETE ON kb_chunks BEGIN
            INSERT INTO kb_fts(kb_fts, rowid, text) VALUES('delete', old.id, old.text); END;
        """)

    def ingest_file(self, path: str | Path) -> int:
        p = Path(path)
        if p.suffix.lower() not in TEXT_EXT or p.stat().st_size > MAX_FILE:
            return 0
        try:
            text = p.read_text(errors="replace", encoding="utf-8")
        except OSError:
            return 0
        src = str(p.resolve())
        self.db.run("DELETE FROM kb_chunks WHERE source=?", (src,))
        chunks = chunk_text(text)
        for i, c in enumerate(chunks):
            self.db.run("INSERT INTO kb_chunks(source,idx,text,ts) VALUES (?,?,?,?)", (src, i, c, time.time()))
        return len(chunks)

    @staticmethod
    def _walk(p: Path):
        if p.is_file():
            yield p
            return
        for root, dirs, names in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for n in sorted(names):
                f = Path(root) / n
                if not cloudfiles.online_only(f):            # a folder scan never downloads online-only OneDrive files
                    yield f

    def ingest_changed(self, path: str | Path) -> dict:
        """Like ingest(), but skips files that haven't changed since last time (used for auto-watched folders)."""
        self.db.script("CREATE TABLE IF NOT EXISTS kb_seen(path TEXT PRIMARY KEY, mtime REAL, size INTEGER);")
        p = Path(os.path.expanduser(str(path)))
        if not p.exists():
            return {"files": 0, "chunks": 0, "skipped": 0}
        files = chunks = skipped = 0
        for f in self._walk(p):
            try:
                st = f.stat()
            except OSError:
                continue
            key = str(f.resolve())
            row = self.db.one("SELECT mtime, size FROM kb_seen WHERE path=?", (key,))
            if row and row["mtime"] == st.st_mtime and row["size"] == st.st_size:
                skipped += 1
                continue
            n = self.ingest_file(f)
            self.db.run("INSERT INTO kb_seen(path,mtime,size) VALUES(?,?,?) ON CONFLICT(path) DO UPDATE SET mtime=?, size=?",
                        (key, st.st_mtime, st.st_size, st.st_mtime, st.st_size))
            if n:
                files, chunks = files + 1, chunks + n
        return {"files": files, "chunks": chunks, "skipped": skipped}

    def ingest(self, path: str | Path) -> dict:
        p = Path(os.path.expanduser(str(path)))
        if not p.exists():
            raise FileNotFoundError(str(p))
        files = chunks = 0
        for f in self._walk(p):
            n = self.ingest_file(f)
            if n:
                files, chunks = files + 1, chunks + n
        return {"files": files, "chunks": chunks}

    def search(self, query: str, k: int = 4) -> list[dict]:
        q = fts_query(query)
        if not q:
            return []
        try:
            return self.db.query(
                "SELECT c.source, snippet(kb_fts, 0, '[', ']', ' … ', 28) AS snippet, c.text "
                "FROM kb_fts JOIN kb_chunks c ON c.id=kb_fts.rowid WHERE kb_fts MATCH ? ORDER BY bm25(kb_fts) LIMIT ?",
                (q, k))
        except Exception:
            return []

    def sources(self) -> list[dict]:
        return self.db.query("SELECT source, COUNT(*) AS chunks FROM kb_chunks GROUP BY source ORDER BY source")

    def remove(self, path: str) -> int:
        return self.db.run("DELETE FROM kb_chunks WHERE source LIKE ?", (str(Path(path).resolve()) + "%",))

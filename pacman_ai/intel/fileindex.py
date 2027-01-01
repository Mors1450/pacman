"""Search your own files, and keep offline knowledge packs.

* Index folders you choose (index.folders) - text, code, markdown, HTML, PDF (pdftotext, or the bundled pypdf), Word/OpenOffice documents.
  Incremental: only changed files are re-read. Deleted files drop out of the index.
* A *knowledge pack* is a named folder of reference documents (a saved wiki, language docs, man pages as text, your course notes...).
  Packs are searched like everything else but can be asked for by name, and work with no internet at all.
* Never indexed: hidden folders, ~/.ssh, ~/.gnupg, Pakman's own data folder, password databases, private keys, .env files, anything named
  like a secret. Text is passed through the secret-redactor before it is stored.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from ..core.knowledge import chunk_text
from ..core.memory import fts_query
from ..util import redact
from ..paths import expand as _expand
from ..winapp import cloudfiles

TEXT_EXT = {".txt", ".md", ".rst", ".py", ".js", ".ts", ".c", ".h", ".cpp", ".java", ".go", ".rs", ".sh", ".json", ".yaml", ".yml",
            ".toml", ".ini", ".cfg", ".csv", ".tex", ".sql", ".org", ".html", ".htm", ".xml"}
DOC_EXT = {".pdf", ".docx", ".odt", ".pptx"}
SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "site-packages", "dist", "build", "target", "cache", "Cache"}
BLOCKED_ROOTS = (".ssh", ".gnupg", ".pacman", ".password-store", ".aws", ".kube", ".config/gcloud")
SECRET_NAME = re.compile(r"(?i)(^\.env|id_rsa|id_ed25519|\.pem$|\.key$|\.kdbx$|\.p12$|\.pfx$|vault|secret|passw|credential|token|known_hosts|\.netrc)")
MAX_TEXT, MAX_DOC = 3 * 1024 * 1024, 40 * 1024 * 1024


class IndexError_(ValueError):
    pass


def blocked(path: Path) -> bool:
    p = path.resolve()
    home = Path.home().resolve()
    return any(p == home / b or home / b in p.parents for b in BLOCKED_ROOTS)


def _strip_xml(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def extract(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".html", ".htm", ".xml"):
        raw = p.read_text(errors="replace", encoding="utf-8")
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        return _strip_xml(raw)
    if ext in TEXT_EXT:
        return p.read_text(errors="replace", encoding="utf-8")
    if ext == ".pdf":
        from ..computer.pdftext import pdf_text
        return pdf_text(p, 60) or ""
    if ext in (".docx", ".odt", ".pptx"):
        try:
            with zipfile.ZipFile(p) as z:
                names = [n for n in z.namelist() if n == "content.xml" or n == "word/document.xml" or n.startswith("ppt/slides/slide")]
                total = sum(z.getinfo(n).file_size for n in names)
                if total > 50 * 1024 * 1024:
                    return ""
                return " ".join(_strip_xml(z.read(n).decode("utf-8", "replace")) for n in sorted(names))
        except (zipfile.BadZipFile, KeyError):
            return ""
    return ""


class FileIndex:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        db.script("""
        CREATE TABLE IF NOT EXISTS idx_files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, pack TEXT DEFAULT '', ts REAL);
        CREATE TABLE IF NOT EXISTS idx_chunks(id INTEGER PRIMARY KEY, path TEXT, idx INTEGER, text TEXT);
        CREATE INDEX IF NOT EXISTS idx_chunks_path ON idx_chunks(path);
        CREATE VIRTUAL TABLE IF NOT EXISTS idx_fts USING fts5(text, content='idx_chunks', content_rowid='id');
        CREATE TRIGGER IF NOT EXISTS idx_ai AFTER INSERT ON idx_chunks BEGIN INSERT INTO idx_fts(rowid, text) VALUES (new.id, new.text); END;
        CREATE TRIGGER IF NOT EXISTS idx_ad AFTER DELETE ON idx_chunks BEGIN
            INSERT INTO idx_fts(idx_fts, rowid, text) VALUES('delete', old.id, old.text); END;
        """)

    # ---- indexing
    def _files(self, root: Path):
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS and not blocked(Path(dirpath) / d)]
            for f in files:
                p = Path(dirpath) / f
                if f.startswith(".") or SECRET_NAME.search(f) or p.is_symlink():
                    continue
                if p.suffix.lower() in TEXT_EXT | DOC_EXT:
                    yield p

    def index_folder(self, folder: str | Path, pack: str = "", max_files: int | None = None) -> dict:
        root = Path(_expand(folder))
        if not root.is_dir():
            raise IndexError_(f"{folder} isn't a folder")
        if blocked(root):
            raise IndexError_("that folder holds private keys or secrets, so I won't index it")
        cap = int(max_files or self.cfg.get("index.max_files", 20000))
        root = root.resolve()
        seen, stats = set(), {"added": 0, "updated": 0, "unchanged": 0, "removed": 0, "skipped": 0, "online_only": 0}
        for p in self._files(root):
            if len(seen) >= cap:
                stats["skipped"] += 1
                continue
            key = str(p)
            seen.add(key)
            try:
                st = p.stat()
            except OSError:
                continue
            if cloudfiles.online_only(st):                   # not on this PC: reading it would download it. An earlier index of
                stats["online_only"] += 1                     # it stays (it is in `seen`), so nothing already found is lost
                continue
            limit = MAX_DOC if p.suffix.lower() in DOC_EXT else MAX_TEXT
            if st.st_size > limit:
                stats["skipped"] += 1
                continue
            row = self.db.one("SELECT mtime,size,pack FROM idx_files WHERE path=?", (key,))
            if row and row["mtime"] == st.st_mtime and row["size"] == st.st_size and row["pack"] == pack:
                stats["unchanged"] += 1
                continue
            try:
                text = redact(extract(p))
            except Exception:  # noqa: BLE001 - one unreadable file must not stop the run
                stats["skipped"] += 1
                continue
            self.db.run("DELETE FROM idx_chunks WHERE path=?", (key,))
            for i, c in enumerate(chunk_text(text)):
                self.db.run("INSERT INTO idx_chunks(path,idx,text) VALUES (?,?,?)", (key, i, c))
            self.db.run("INSERT OR REPLACE INTO idx_files(path,mtime,size,pack,ts) VALUES (?,?,?,?,?)", (key, st.st_mtime, st.st_size, pack, time.time()))
            stats["updated" if row else "added"] += 1
        for r in self.db.query("SELECT path FROM idx_files WHERE path LIKE ? AND pack=?", (str(root) + os.sep + "%", pack)):
            if r["path"] not in seen:
                self.db.run("DELETE FROM idx_chunks WHERE path=?", (r["path"],))
                self.db.run("DELETE FROM idx_files WHERE path=?", (r["path"],))
                stats["removed"] += 1
        return stats

    def index_all(self) -> dict:
        total = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0, "skipped": 0, "online_only": 0}
        for f in self.cfg.get("index.folders", []) or []:
            try:
                for k, v in self.index_folder(f).items():
                    total[k] += v
            except IndexError_:
                continue
        for name, folder in (self.cfg.get("index.packs", {}) or {}).items():
            try:
                for k, v in self.index_folder(folder, pack=name).items():
                    total[k] += v
            except IndexError_:
                continue
        return total

    # ---- folders and packs (settings)
    def add_folder(self, folder: str) -> str:
        root = Path(_expand(folder))
        if not root.is_dir():
            raise IndexError_(f"{folder} isn't a folder")
        if blocked(root):
            raise IndexError_("that folder holds private keys or secrets, so I won't index it")
        folders = list(self.cfg.get("index.folders", []) or [])
        if str(root.resolve()) not in folders:
            folders.append(str(root.resolve()))
            self.cfg.set("index.folders", folders)
        s = self.index_folder(root)
        online = (f" {s['online_only']} online-only OneDrive file(s) left out: reading them would download them."
                  if s.get("online_only") else "")
        return f"Indexed {root}: {s['added']} files added, {s['skipped']} skipped.{online} I'll keep it up to date."

    def add_pack(self, name: str, folder: str) -> str:
        name = re.sub(r"[^\w .-]", "", name).strip()[:40]
        if not name:
            raise IndexError_("give the pack a name")
        s = self.index_folder(folder, pack=name)
        packs = dict(self.cfg.get("index.packs", {}) or {})
        packs[name] = str(Path(_expand(folder)).resolve())
        self.cfg.set("index.packs", packs)
        return f"Knowledge pack '{name}': {s['added']} documents ready for offline search."

    def remove(self, what: str) -> str:
        """Remove a pack by name or a folder by path."""
        packs = dict(self.cfg.get("index.packs", {}) or {})
        if what in packs:
            paths_ = [r["path"] for r in self.db.query("SELECT path FROM idx_files WHERE pack=?", (what,))]
            for p in paths_:
                self.db.run("DELETE FROM idx_chunks WHERE path=?", (p,))
            self.db.run("DELETE FROM idx_files WHERE pack=?", (what,))
            packs.pop(what)
            self.cfg.set("index.packs", packs)
            return f"Removed pack '{what}' ({len(paths_)} documents)."
        root = str(Path(_expand(what)).resolve())
        rows = self.db.query("SELECT path FROM idx_files WHERE path LIKE ? AND pack=''", (root + os.sep + "%",))
        for r in rows:
            self.db.run("DELETE FROM idx_chunks WHERE path=?", (r["path"],))
            self.db.run("DELETE FROM idx_files WHERE path=?", (r["path"],))
        self.cfg.set("index.folders", [f for f in (self.cfg.get("index.folders", []) or []) if f != root])
        return f"Stopped indexing {root} ({len(rows)} files forgotten)."

    # ---- search
    def search(self, query: str, k: int = 6, pack: str = "") -> list[dict]:
        q = fts_query(query)
        if not q:
            return []
        sql = ("SELECT c.path, f.pack, snippet(idx_fts, 0, '[', ']', ' … ', 30) AS snippet FROM idx_fts "
               "JOIN idx_chunks c ON c.id=idx_fts.rowid JOIN idx_files f ON f.path=c.path WHERE idx_fts MATCH ?")
        args: list = [q]
        if pack:
            sql += " AND f.pack=?"
            args.append(pack)
        sql += " ORDER BY bm25(idx_fts) LIMIT ?"
        args.append(max(1, min(int(k) * 3, 60)))
        try:
            rows = self.db.query(sql, args)
        except Exception:  # noqa: BLE001
            return []
        seen, out = set(), []
        for r in rows:                        # one hit per file: the best passage
            if r["path"] in seen:
                continue
            seen.add(r["path"])
            out.append(r)
            if len(out) >= k:
                break
        return out

    def status(self) -> str:
        n = self.db.one("SELECT COUNT(*) n FROM idx_files")["n"]
        packs = self.db.query("SELECT pack, COUNT(*) n FROM idx_files WHERE pack!='' GROUP BY pack")
        folders = self.cfg.get("index.folders", []) or []
        lines = [f"{n} files indexed from {len(folders)} folder(s)" + (": " + ", ".join(folders) if folders else "")]
        lines += [f"pack '{p['pack']}': {p['n']} documents" for p in packs]
        if not folders and not packs:
            lines.append("Nothing is indexed yet. Say: 'index my Documents folder'.")
        return "\n".join(lines)

    @staticmethod
    def render(rows: list[dict]) -> str:
        if not rows:
            return "No matches in your indexed files."
        return "\n".join(f"{r['path']}" + (f"  (pack: {r['pack']})" if r["pack"] else "") + f"\n   {r['snippet'].replace(chr(10), ' ')}" for r in rows)

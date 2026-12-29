"""Undo for multi-file code jobs. Every code job (code.build, a coding mission) is ONE change set: for each file it touches Pakman
keeps the original bytes (or "didn't exist") the first time it writes it, and the SHA-256 of what it wrote last. Undo restores the
originals and deletes files the job created - but only files still exactly as Pakman left them. A file you edited afterwards is
never overwritten: it is listed as skipped so nothing of yours is lost.

Originals live in <data>/changesets/<id>/ (not in the general backup rotation, which may prune). Everything is local."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from pathlib import Path

from .. import paths

KEEP = 40                                    # change sets kept (oldest originals are deleted)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(p: Path) -> str | None:
    try:
        return _sha(p.read_bytes())
    except OSError:
        return None


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".pakman-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _inside(root: Path, target: Path) -> bool:
    """True if target (following any junction/symlink on the way) is still inside root."""
    try:
        return root.resolve() in target.resolve().parents
    except OSError:
        return False


class ChangeSets:
    def __init__(self, db, store: Path | None = None, audit=None):
        self.db, self.audit = db, audit
        self.store = Path(store) if store else paths.sub("changesets")
        db.script("""
        CREATE TABLE IF NOT EXISTS code_changesets(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, root TEXT, title TEXT, status TEXT);
        CREATE TABLE IF NOT EXISTS code_changes(cs INTEGER, rel TEXT, existed INTEGER, after_sha TEXT, PRIMARY KEY(cs, rel));
        """)

    # ------------------------------------------------------------------ recording
    def begin(self, root: Path | str, title: str) -> int:
        self.db.run("INSERT INTO code_changesets(ts, root, title, status) VALUES (?,?,?,?)", (time.time(), str(root), str(title)[:300], "open"))
        cs = int(self.db.one("SELECT MAX(id) AS id FROM code_changesets")["id"])
        self._prune()
        return cs

    def write(self, cs: int, root: Path, target: Path, data: bytes) -> None:
        """Write `data` to `target` (inside `root`) as part of change set `cs`, keeping the original the first time."""
        rel = str(target.relative_to(root))
        row = self.db.one("SELECT rel FROM code_changes WHERE cs=? AND rel=?", (cs, rel))
        if row is None:
            existed = target.exists()
            if existed:
                keep = self.store / str(cs) / rel
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, keep)
            self.db.run("INSERT INTO code_changes(cs, rel, existed, after_sha) VALUES (?,?,?,?)", (cs, rel, int(existed), None))
        _atomic_write(target, data)
        self.db.run("UPDATE code_changes SET after_sha=? WHERE cs=? AND rel=?", (_sha(data), cs, rel))

    def close(self, cs: int, status: str) -> None:
        self.db.run("UPDATE code_changesets SET status=? WHERE id=? AND status='open'", (status, cs))

    # ------------------------------------------------------------------ looking
    def get(self, cs: int) -> dict | None:
        row = self.db.one("SELECT * FROM code_changesets WHERE id=?", (int(cs),))
        if not row:
            return None
        root = Path(row["root"])
        files = []
        for r in self.db.query("SELECT * FROM code_changes WHERE cs=? ORDER BY rel", (int(cs),)):
            now = _sha_file(root / r["rel"])
            files.append({"path": r["rel"], "new": not r["existed"],
                          "edited_since": now is not None and r["after_sha"] is not None and now != r["after_sha"],
                          "missing": now is None})
        return {"id": row["id"], "ts": row["ts"], "root": row["root"], "title": row["title"], "status": row["status"], "files": files}

    def recent(self, n: int = 10, root: str | None = None) -> list[dict]:
        q, args = "SELECT id FROM code_changesets", ()
        if root:
            q, args = q + " WHERE root=?", (str(root),)
        return [self.get(r["id"]) for r in self.db.query(q + " ORDER BY id DESC LIMIT ?", args + (int(n),))]

    def report(self, n: int = 8) -> str:
        sets = self.recent(n)
        if not sets:
            return "No code changes recorded yet."
        lines = []
        for c in sets:
            new = sum(f["new"] for f in c["files"])
            lines.append(f"#{c['id']} {time.strftime('%d %b %H:%M', time.localtime(c['ts']))} [{c['status']}] {c['title'][:70]} - "
                         f"{len(c['files'])} file(s) ({new} new) in {c['root']}")
        return "\n".join(lines) + "\nUndo one with code.undo id=<number>."

    def diff(self, cs: int | str | None = None, max_lines: int = 400) -> str:
        """Exactly what a code job changed: a unified diff of every file, original (kept the first time it was written)
        against the file now. New files show in full, deleted ones as removed. Secrets are redacted."""
        import difflib
        from ..util import redact
        cs = self.latest() if cs in (None, "", "latest") else int(str(cs).lstrip("#"))
        c = self.get(cs) if cs is not None else None
        if not c:
            return "No such code change."
        root = Path(c["root"])
        out, added, removed = [], 0, 0
        for f in c["files"]:
            rel = f["path"]
            old_p = self.store / str(cs) / rel
            try:
                before = old_p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if not f["new"] and old_p.is_file() else []
                after = (root / rel).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if (root / rel).is_file() else []
            except OSError as e:
                out.append(f"--- {rel}: couldn't read ({e})\n")
                continue
            d = list(difflib.unified_diff(before, after, fromfile=("/dev/null" if f["new"] else f"a/{rel}"), tofile=f"b/{rel}", n=3))
            added += sum(1 for x in d if x.startswith("+") and not x.startswith("+++"))
            removed += sum(1 for x in d if x.startswith("-") and not x.startswith("---"))
            if f["edited_since"]:
                out.append(f"# note: {rel} was edited after Pakman wrote it - the diff shows the file as it is now\n")
            out += [x if x.endswith("\n") else x + "\n" for x in d]
        if not out:
            return f"Change #{cs} changed no file content."
        head = f"Change #{cs} ({c['title'][:60]}): {len(c['files'])} file(s), +{added} -{removed} lines\n"
        body = out[:max_lines]
        more = f"... ({len(out) - max_lines} more diff lines - code.diff shows the rest with max_lines)\n" if len(out) > max_lines else ""
        return redact(head + "".join(body) + more)

    # ------------------------------------------------------------------ undo
    def latest(self) -> int | None:
        row = self.db.one("SELECT MAX(id) AS id FROM code_changesets WHERE status NOT IN ('undone')")
        return int(row["id"]) if row and row["id"] is not None else None

    def undo(self, cs: int | str | None) -> str:
        if cs in (None, "", 0, "0", "last", "latest"):
            cs = self.latest()
            if cs is None:
                return "There's no code change to undo."
        cs = int(cs)
        c = self.get(cs)
        if c is None:
            raise ValueError(f"no code change #{cs}")
        if c["status"] == "undone":
            return f"Change #{cs} was already undone."
        root = Path(c["root"])
        restored, deleted, skipped = [], [], []
        after = self.store / str(cs) / "_before-undo"               # what the job left, so the undo itself can be reversed by hand
        for f in c["files"]:
            target = root / f["path"]
            if not _inside(root, target):
                skipped.append(f"{f['path']} (it now points outside the project folder - a link or junction - so I won't touch it)")
                continue
            if f["edited_since"]:
                skipped.append(f"{f['path']} (you changed it after Pakman did - left as it is)")
                continue
            if target.is_file():
                (after / f["path"]).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, after / f["path"])
            if f["new"]:
                if target.exists():
                    target.unlink()
                deleted.append(f["path"])
                continue
            keep = self.store / str(cs) / f["path"]
            if not keep.exists():
                skipped.append(f"{f['path']} (the saved original is gone)")
                continue
            _atomic_write(target, keep.read_bytes())
            if _sha_file(target) != _sha_file(keep):                          # read back before calling it restored
                skipped.append(f"{f['path']} (restore didn't read back the same)")
                continue
            restored.append(f["path"])
        for d in sorted({(root / p).parent for p in deleted}, key=lambda x: -len(x.parts)):   # tidy folders the job created, if now empty
            try:
                while d != root and root in d.parents and not any(d.iterdir()):
                    d.rmdir()
                    d = d.parent
            except OSError:
                pass
        self.db.run("UPDATE code_changesets SET status=? WHERE id=?", ("undone" if not skipped else "partly undone", int(cs)))
        if self.audit is not None:
            self.audit.log("code_undo", changeset=int(cs), restored=len(restored), deleted=len(deleted), skipped=len(skipped))
        out = [f"Undid code change #{cs} in {root}:"]
        if restored:
            out.append(f"  restored {len(restored)} file(s): " + ", ".join(restored[:12]))
        if deleted:
            out.append(f"  removed {len(deleted)} file(s) it had created: " + ", ".join(deleted[:12]))
        if skipped:
            out.append("  NOT touched:\n    " + "\n    ".join(skipped))
        if not (restored or deleted or skipped):
            out.append("  nothing to undo (it didn't write any files)")
        elif restored or deleted:
            out.append(f"  (the versions it replaced are kept in {after} in case you want any back)")
        return "\n".join(out)

    def _prune(self) -> None:
        old = [r["id"] for r in self.db.query("SELECT id FROM code_changesets ORDER BY id DESC LIMIT -1 OFFSET ?", (KEEP,))]
        for cs in old:
            shutil.rmtree(self.store / str(cs), ignore_errors=True)
            self.db.run("DELETE FROM code_changes WHERE cs=?", (cs,))
            self.db.run("DELETE FROM code_changesets WHERE id=?", (cs,))

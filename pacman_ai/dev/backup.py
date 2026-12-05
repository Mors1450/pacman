"""Backups and rollback.

* snapshots  - tar.gz of PacMan's own code, config and database; restorable (and the restore itself is
               snapshotted first, so a rollback can be rolled back)
* file backups - every file PacMan overwrites or deletes is copied aside first
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path

from .. import paths


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    dest = dest.resolve()
    for m in tar.getmembers():
        target = (dest / m.name).resolve()
        if not (m.isreg() or m.isdir()) or m.name.startswith("/") or ".." in Path(m.name).parts \
                or not str(target).startswith(str(dest)):
            raise ValueError(f"unsafe entry in archive: {m.name}")
    tar.extractall(dest)



def _key(path) -> str:
    """A file name that stands for a full path on any OS (no slashes, backslashes or drive colons)."""
    full = str(Path(path).resolve())
    for ch in ("\\", "/", ":"):
        full = full.replace(ch, "__")
    return full.strip("_") or "file"


class BackupManager:
    def __init__(self, cfg, db=None):
        self.cfg, self.db = cfg, db
        self.dir = paths.sub("backups")
        self.files_dir = paths.sub("backups", "files")

    # ---- snapshots
    def snapshot(self, label: str = "manual") -> Path:
        label = "".join(c for c in label if c.isalnum() or c in "-_")[:30] or "manual"
        name = f"snap_{time.strftime('%Y%m%d-%H%M%S')}_{label}.tar.gz"
        out = self.dir / name
        with tempfile.TemporaryDirectory() as tmp:
            with tarfile.open(out, "w:gz") as tar:
                tar.add(paths.PKG_DIR, arcname="code/pacman_ai",
                        filter=lambda ti: None if "__pycache__" in ti.name else ti)
                plug = paths.PROJECT_DIR / "plugins_builtin"
                if plug.exists():
                    tar.add(plug, arcname="code/plugins_builtin", filter=lambda ti: None if "__pycache__" in ti.name else ti)
                cfgp = paths.file("config.json")
                if cfgp.exists():
                    tar.add(cfgp, arcname="config/config.json")
                dbp = paths.file("pacman.db")
                if dbp.exists():
                    copy = Path(tmp) / "pacman.db"
                    src, dst = sqlite3.connect(str(dbp)), sqlite3.connect(str(copy))
                    src.backup(dst)
                    src.close(), dst.close()
                    tar.add(copy, arcname="data/pacman.db")
        os.chmod(out, 0o600)
        self._prune()
        return out

    def list(self) -> list[dict]:
        rows = []
        for p in sorted(self.dir.glob("snap_*.tar.gz"), reverse=True):
            st = p.stat()
            rows.append({"name": p.name, "size": st.st_size, "time": st.st_mtime})
        return rows

    def _prune(self) -> None:
        keep = int(self.cfg.get("backups.keep", 10))
        for old in self.list()[keep:]:
            (self.dir / old["name"]).unlink(missing_ok=True)

    def restore(self, name: str, what: str = "code") -> str:
        """what = code | config | data | all. Code restore also removes .py files added since the snapshot."""
        arc = self.dir / Path(name).name
        if not arc.exists():
            raise FileNotFoundError(f"no such snapshot: {name}")
        safety = self.snapshot("pre-restore")
        restored = []
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            with tarfile.open(arc) as tar:
                _safe_extract(tar, tmp_p)
            if what in ("code", "all") and (tmp_p / "code/pacman_ai").exists():
                src = tmp_p / "code/pacman_ai"
                wanted = {p.relative_to(src) for p in src.rglob("*.py")}
                for p in list(paths.PKG_DIR.rglob("*.py")):
                    if "__pycache__" not in p.parts and p.relative_to(paths.PKG_DIR) not in wanted:
                        p.unlink()
                for p in src.rglob("*"):
                    if p.is_file():
                        t = paths.PKG_DIR / p.relative_to(src)
                        t.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(p, t)
                restored.append("code")
            if what in ("config", "all") and (tmp_p / "config/config.json").exists():
                shutil.copy2(tmp_p / "config/config.json", paths.file("config.json"))
                restored.append("config")
            if what in ("data", "all") and (tmp_p / "data/pacman.db").exists():
                shutil.copy2(tmp_p / "data/pacman.db", paths.file("pacman.db"))
                restored.append("data (restart PacMan to reload)")
        return f"restored {', '.join(restored) or 'nothing'} from {arc.name} (safety snapshot: {safety.name})"

    # ---- per-file backups
    def backup_file(self, path: str | Path) -> Path | None:
        p = Path(path)
        if not p.is_file():
            return None
        name = _key(p)
        t = time.time()
        while True:   # millisecond slots, never overwrite an earlier version made in the same second
            slot = self.files_dir / (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + f"-{int(t * 1000) % 1000:03d}")
            if not (slot / name).exists():
                break
            t += 0.001
        slot.mkdir(parents=True, exist_ok=True)
        dst = slot / name
        shutil.copy2(p, dst)
        self._prune_files()
        return dst

    def file_versions(self, path: str | Path) -> list[Path]:
        key = _key(path)
        return sorted(self.files_dir.glob(f"*/{key}"), reverse=True)

    def restore_file(self, path: str | Path, version: int = 0) -> str:
        versions = self.file_versions(path)
        if not versions:
            raise FileNotFoundError(f"no backups of {path}")
        src = versions[min(version, len(versions) - 1)]
        self.backup_file(path)
        shutil.copy2(src, path)
        return f"restored {path} from {src.parent.name}"

    def _prune_files(self, keep_slots: int = 300) -> None:
        slots = sorted(p for p in self.files_dir.iterdir() if p.is_dir())
        for old in slots[:-keep_slots]:
            shutil.rmtree(old, ignore_errors=True)

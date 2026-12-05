"""Automatic backups: a verified full backup every night, the newest few kept, optionally copied to a second place (USB stick, other disk).

Uses the same one-file format as `pacman-ai export` (see fullbackup.py), so any of them restores with `pacman-ai import`. A backup that fails
its own checksum check is reported loudly and never counts as "the latest good one". Nothing is deleted except OLD AUTOMATIC backups
(files named pacman-auto-*.pmbak) beyond `backup.keep`; your own exports are never touched.
Honest limits: this is a copy on the same computer unless you set `backup.copy_to` to another drive. The AI model files themselves (Ollama's
downloaded models) are not included - they're large and re-downloadable; your training data and memories are."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from .. import paths
from . import fullbackup

PREFIX = "pacman-auto-"


def _dir(cfg) -> Path:
    return paths.sub("backups")


def existing(cfg) -> list[Path]:
    return sorted(_dir(cfg).glob(f"{PREFIX}*.pmbak"))


def _changed_since(cfg, since: float, home: Path) -> bool:
    """Has anything backed up changed after `since`? (database, settings, vault - the files that matter)"""
    for name in ("pacman.db", "pacman.db-wal", "config.json", "vault.enc"):
        p = home / name
        try:
            if p.exists() and p.stat().st_mtime > since:
                return True
        except OSError:
            return True
    return False


def run(cfg, home: Path | None = None, force: bool = False, now=time.time) -> dict:
    """Make one backup now (unless nothing changed since the last one). Returns {"ok", "path", "msg"}."""
    home = Path(home) if home else paths.home()
    have = existing(cfg)
    if have and not force:
        last = have[-1].stat().st_mtime
        if not _changed_since(cfg, last, home):
            return {"ok": True, "path": str(have[-1]), "msg": f"Nothing has changed since the last backup ({time.strftime('%b %d %H:%M', time.localtime(last))}).", "skipped": True}
    out = _dir(cfg) / f"{PREFIX}{time.strftime('%Y%m%d-%H%M%S', time.localtime(now()))}.pmbak"
    try:
        path, manifest = fullbackup.export(out, None, False, home)
        fullbackup.inspect(path)                               # re-read it and check every checksum: an unreadable backup is not a backup
        fullbackup._read(Path(path), None)
    except Exception as e:  # noqa: BLE001
        try:
            Path(out).unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "path": "", "msg": f"Backup FAILED: {e}"}
    msg = f"Backed up {len(manifest.get('files', {}))} files to {path.name} ({path.stat().st_size // 1024} KB), checksums verified."
    copy_to = str(cfg.get("backup.copy_to") or "").strip()
    if copy_to:
        try:
            dest = Path(copy_to).expanduser()
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest / path.name)
            msg += f" Also copied to {dest}."
        except OSError as e:
            msg += f" (Could not copy to {copy_to}: {e})"
            return {"ok": True, "path": str(path), "msg": msg, "copy_failed": True}
    keep = max(1, int(cfg.get("backup.keep", 7)))
    for old in existing(cfg)[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass
    return {"ok": True, "path": str(path), "msg": msg}


def status(cfg) -> str:
    have = existing(cfg)
    if not have:
        return "No automatic backups yet. Say 'back up now'. " + ("Nightly backups are on." if cfg.get("backup.auto", True) else "Nightly backups are OFF (backup.auto).")
    last = have[-1]
    age = (time.time() - last.stat().st_mtime) / 3600
    where = str(cfg.get("backup.copy_to") or "") or "only on this computer (set backup.copy_to to a USB/other drive for a second copy)"
    return (f"{len(have)} automatic backup(s), newest {last.name} ({age:.0f} h ago, {last.stat().st_size // 1024} KB). Kept: {cfg.get('backup.keep', 7)}. "
            f"Stored {where}. Restore with: pacman-ai import {last}")

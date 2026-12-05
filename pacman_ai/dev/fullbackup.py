"""One-file backup and restore of EVERYTHING PacMan knows: memory, settings, flashcards, routines, notes, goals,
the encrypted vault, designs, audit log. Move to a new PC with two commands:

    pacman-ai export  --password ...      (old PC)
    pacman-ai import  backup.pmbak --password ...   (new PC)

* Every file is checksummed in a manifest; a restore verifies them before touching anything.
* The database is copied with SQLite's online backup, so it's consistent even while PacMan runs.
* The vault stays encrypted inside the archive; --password additionally encrypts the whole file (needs `cryptography`).
* Before a restore overwrites anything, your current data is exported to backups/ so the restore itself can be undone.
* Not included: old backups, emergency-stop flag, the HUD token and phone pairing (they're per-install secrets), voice
  files unless you ask (they're large and re-downloadable)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path

from .. import __version__, paths

MAGIC = b"PMBK1"
MAX_FILE = 200 * 1024 * 1024
SKIP_DIRS = {"backups", "__pycache__", "tmp", "cache", "voices"}
SKIP_NAMES = {"ESTOP", "hud_token", "phone_pair.json", "pacman.sock", "daemon.lock", "pacman.db-wal", "pacman.db-shm",
              "crash.log", "selftest.txt"}
SKIP_SUFFIX = (".sock", ".pid", ".tmp", ".lock")
SENSITIVE = ("vault.enc", "config.json", "pacman.db")


class BackupError(Exception):
    pass


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _derive(password: str, salt: bytes) -> bytes:
    return base64.urlsafe_b64encode(hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32))


def _fernet(password: str, salt: bytes):
    try:
        from cryptography.fernet import Fernet
    except ImportError as e:
        raise BackupError("password protection needs the 'cryptography' package: sudo apt install python3-cryptography") from e
    return Fernet(_derive(password, salt))


def _db_bytes(path: Path) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "db"
        src, dst = sqlite3.connect(str(path)), sqlite3.connect(str(copy))
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        return copy.read_bytes()


def _walk(home: Path, voices: bool):
    skip_dirs = SKIP_DIRS - ({"voices"} if voices else set())
    for dirpath, dirs, files in os.walk(home):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            p = Path(dirpath) / f
            if f in SKIP_NAMES or f.endswith(SKIP_SUFFIX) or p.is_symlink():
                continue
            yield p


def export(out: str | Path | None = None, password: str | None = None, include_voices: bool = False,
           home: Path | None = None) -> tuple[Path, dict]:
    home = Path(home) if home else paths.home()
    out = Path(out) if out else paths.sub("backups") / f"pacman-full-{time.strftime('%Y%m%d-%H%M%S')}.pmbak"
    files, skipped, manifest = {}, [], {"format": 1, "version": __version__, "created": time.time(), "files": {}}
    for p in _walk(home, include_voices):
        rel = p.relative_to(home).as_posix()
        try:
            if p.stat().st_size > MAX_FILE:
                skipped.append(rel)
                continue
            data = _db_bytes(p) if rel == "pacman.db" else p.read_bytes()
        except (OSError, sqlite3.Error) as e:
            skipped.append(f"{rel} ({e.__class__.__name__})")
            continue
        files[rel] = data
        manifest["files"][rel] = _sha(data)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name, data):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode = len(data), int(time.time()), 0o600
            tar.addfile(ti, io.BytesIO(data))
        add("manifest.json", json.dumps(manifest, indent=1).encode())
        for rel, data in files.items():
            add("home/" + rel, data)
    blob = buf.getvalue()
    if password:
        salt = os.urandom(16)
        blob = MAGIC + salt + _fernet(password, salt).encrypt(blob)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_bytes(blob)
    os.chmod(tmp, 0o600)
    os.replace(tmp, out)
    manifest["skipped"], manifest["encrypted"], manifest["bytes"] = skipped, bool(password), len(blob)
    return out, manifest


def _open(path: Path, password: str | None) -> bytes:
    if not path.is_file():
        raise BackupError(f"{path} doesn't exist")
    blob = path.read_bytes()
    if blob.startswith(MAGIC):
        if not password:
            raise BackupError("this backup is password-protected: add --password")
        salt, token = blob[len(MAGIC):len(MAGIC) + 16], blob[len(MAGIC) + 16:]
        try:
            return _fernet(password, salt).decrypt(token)
        except Exception as e:  # noqa: BLE001 - InvalidToken or a bad file: same answer for the user
            if isinstance(e, BackupError):
                raise
            raise BackupError("wrong password, or the backup is damaged") from e
    return blob


def _read(path: Path, password: str | None) -> tuple[dict, dict[str, bytes]]:
    raw = _open(path, password)
    try:
        tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as e:
        raise BackupError("that doesn't look like a PacMan backup (or it's damaged)") from e
    files, manifest = {}, None
    with tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if not m.isreg() or m.name.startswith("/") or ".." in parts:
                raise BackupError(f"unsafe entry in backup: {m.name}")
            data = tar.extractfile(m).read()
            if m.name == "manifest.json":
                manifest = json.loads(data)
            elif parts[0] == "home":
                files["/".join(parts[1:])] = data
    if manifest is None:
        raise BackupError("the backup has no manifest")
    bad = [r for r, h in manifest["files"].items() if r not in files or _sha(files[r]) != h]
    if bad:
        raise BackupError(f"the backup is damaged ({len(bad)} files failed their checksum, e.g. {bad[0]})")
    return manifest, files


def inspect(path: str | Path, password: str | None = None) -> dict:
    manifest, files = _read(Path(path), password)
    return {"version": manifest.get("version"), "created": manifest.get("created"), "files": len(files),
            "bytes": sum(len(v) for v in files.values()), "has_vault": "vault.enc" in files,
            "has_database": "pacman.db" in files}


def restore(path: str | Path, password: str | None = None, dry_run: bool = False, home: Path | None = None,
            running: bool = False, force: bool = False) -> dict:
    """Verify the archive, export the current data as an undo point, then write every file back."""
    home = Path(home) if home else paths.home()
    manifest, files = _read(Path(path), password)
    if running and not force:
        raise BackupError("PacMan's background service is running. Stop it first "
                          "(systemctl --user stop pacman-daemon) or add --force.")
    summary = {"files": len(files), "from_version": manifest.get("version"), "dry_run": dry_run}
    if dry_run:
        return summary
    undo = None
    if any(True for _ in _walk(home, False)):
        undo, _ = export(home / "backups" / f"before-restore-{time.strftime('%Y%m%d-%H%M%S')}.pmbak", None, False, home)
    for rel, data in files.items():
        dest = (home / rel).resolve()
        if not str(dest).startswith(str(home.resolve()) + os.sep):
            raise BackupError(f"refusing to write outside PacMan's folder: {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".restoring")
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600 if rel in SENSITIVE else 0o644)
        os.replace(tmp, dest)
    for stale in ("pacman.db-wal", "pacman.db-shm"):       # leftovers would be replayed over the restored database
        (home / stale).unlink(missing_ok=True)
    summary["undo_point"] = str(undo) if undo else None
    return summary

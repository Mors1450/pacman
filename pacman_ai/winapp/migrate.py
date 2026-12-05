"""Bring an existing PacMan (the Linux/WSL one, or an export file) into the Windows app WITHOUT losing or overwriting anything:
every import first zips your current Windows data into backups/pre-import-*.zip. Linux-only settings (paths, audio device names) are not copied."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path

# settings sections that only make sense on the machine they came from
SKIP_SECTIONS = {"security", "audio", "app", "hud"}
SKIP_KEYS = {"voice.enabled", "voice.piper_model", "voice.vosk_model", "voice.piper_voice", "brain.ollama_url", "face.browser", "face.size"}
COPY_FILES = ("vault.enc", "voiceprint.json", "phone_pair.json", "plugins.json")
COPY_DIRS = ("voices", "models", "cards", "notes", "projects", "knowledge")


def candidates(home: Path | None = None) -> list[dict]:
    """Places an older PacMan's data might be."""
    found: list[dict] = []
    home = home or Path.home()

    def add(p: Path, label: str):
        try:
            if (p / "pacman.db").exists() or (p / "config.json").exists():
                found.append({"path": str(p), "label": label})
        except OSError:
            pass
    add(home / ".pacman", "A .pacman folder in your user profile")
    for root in (r"\\wsl.localhost", r"\\wsl$"):
        try:
            for distro in os.listdir(root):
                hp = Path(root) / distro / "home"
                for user in os.listdir(hp):
                    add(hp / user / ".pacman", f"WSL ({distro}, {user})")
        except OSError:
            continue
    for d in ("Downloads", "Desktop", "Documents"):
        try:
            for f in sorted((home / d).glob("*.pmbak")):
                found.append({"path": str(f), "label": f"Backup file {f.name}"})
        except OSError:
            pass
    return found


def backup_current(dst: Path) -> Path:
    """Zip everything in the data folder (except earlier backups) so any import can be undone by hand."""
    out_dir = dst / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"pre-import-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in dst.rglob("*"):
            if p.is_file() and "backups" not in p.relative_to(dst).parts and p.suffix != ".lock" and p.name != "mic_level.json":
                try:
                    z.write(p, p.relative_to(dst).as_posix())
                except OSError:
                    pass
    return out


def is_fresh(db_path: Path) -> bool:
    """True if the Windows database has nothing worth keeping yet."""
    if not db_path.exists():
        return True
    try:
        con = sqlite3.connect(str(db_path))
        try:
            n = 0
            for t in ("memories", "episodes", "goals", "traces", "interactions"):
                try:
                    n += con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                except sqlite3.Error:
                    pass
            return n == 0
        finally:
            con.close()
    except sqlite3.Error:
        return False


def _merge_config(src_cfg: Path, dst_cfg: Path) -> list[str]:
    try:
        old = json.loads(src_cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    try:
        cur = json.loads(dst_cfg.read_text(encoding="utf-8")) if dst_cfg.exists() else {}
    except (OSError, ValueError):
        cur = {}
    taken: list[str] = []

    def walk(o: dict, c: dict, prefix: str = ""):
        for k, v in o.items():
            key = prefix + k
            if (not prefix and k in SKIP_SECTIONS) or key in SKIP_KEYS:
                continue
            if isinstance(v, dict):
                walk(v, c.setdefault(k, {}) if isinstance(c.get(k, {}), dict) else {}, key + ".")
                continue
            if isinstance(v, str) and (v.startswith("/") or v.startswith("~/")):      # a Linux path
                continue
            if k not in c:                                                              # never override what the Windows app already decided
                c[k] = v
                taken.append(key)
    walk(old, cur)
    dst_cfg.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return taken


def import_folder(src: Path, dst: Path) -> dict:
    """Copy memory, conversations, settings, voice print and projects from an old data folder. Returns a report."""
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        raise ValueError("that isn't a folder")
    if src.resolve() == dst.resolve():
        raise ValueError("that's the Windows app's own data folder")
    if not (src / "pacman.db").exists() and not (src / "config.json").exists():
        raise ValueError("that folder doesn't look like PacMan data (no pacman.db or config.json)")
    report = {"backup": str(backup_current(dst)), "copied": [], "kept": [], "notes": []}
    db_src, db_dst = src / "pacman.db", dst / "pacman.db"
    if db_src.exists():
        if is_fresh(db_dst):
            shutil.copy2(db_src, db_dst)
            for ext in ("-wal", "-shm"):
                if (src / f"pacman.db{ext}").exists():
                    shutil.copy2(src / f"pacman.db{ext}", dst / f"pacman.db{ext}")
            report["copied"].append("memory + conversations (pacman.db)")
        else:
            side = dst / "imported"
            side.mkdir(exist_ok=True)
            target = side / f"pacman-old-{time.strftime('%Y%m%d-%H%M%S')}.db"
            shutil.copy2(db_src, target)
            report["notes"].append(f"your Windows memory already has content, so the old one was saved beside it as {target.name}, not merged")
    if (src / "config.json").exists():
        took = _merge_config(src / "config.json", dst / "config.json")
        report["copied"].append(f"{len(took)} settings (Linux-only ones skipped)")
    for name in COPY_FILES:
        if (src / name).exists():
            if (dst / name).exists():
                report["kept"].append(name)
            else:
                shutil.copy2(src / name, dst / name)
                report["copied"].append(name)
    for name in COPY_DIRS:
        s = src / name
        if s.is_dir():
            d = dst / name
            d.mkdir(exist_ok=True)
            n = 0
            for item in s.rglob("*"):
                if item.is_file():
                    t = d / item.relative_to(s)
                    if not t.exists():
                        t.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, t)
                        n += 1
            if n:
                report["copied"].append(f"{n} files in {name}/")
    return report


def import_any(src: str, dst: Path, password: str | None = None) -> dict:
    p = Path(src.strip().strip('"'))
    if p.is_dir():
        return import_folder(p, dst)
    if p.suffix.lower() == ".pmbak" and p.is_file():
        from ..dev import fullbackup
        res = fullbackup.restore(str(p), password, dry_run=False, running=False, force=True)
        return {"backup": str(res.get("undo_point", "")), "copied": [f"{res['files']} files from the export"], "kept": [], "notes": []}
    raise ValueError("choose a PacMan data folder or a .pmbak export file")

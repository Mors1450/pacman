"""PC cleanup. Default is a PREVIEW (dry run). Applying it needs your approval (HIGH risk tool). It only touches things that are safe to
rebuild or are already trash; old downloads are MOVED to PacMan's recoverable trash, never unlinked. System-level cleanup (apt, journal)
is given back as exact commands for you to approve through the terminal tool, because those need sudo."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .. import paths
from ..util import human_bytes

CATEGORIES = ("cache", "trash", "pycache", "screens", "downloads")


def _size(p: Path) -> int:
    try:
        return p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())
    except OSError:
        return 0


def _old_files(root: Path, days: float, deadline: float):
    cutoff = time.time() - days * 86400
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        if time.time() > deadline:
            return
        for f in files:
            p = Path(dirpath) / f
            try:
                if not p.is_symlink() and max(p.stat().st_mtime, p.stat().st_atime) < cutoff:
                    yield p
            except OSError:
                continue


def plan(categories: list[str], home: Path | None = None) -> list[dict]:
    home = home or Path.home()
    deadline = time.time() + 25
    items = []
    for c in categories:
        if c not in CATEGORIES:
            raise ValueError(f"unknown category '{c}' (choose from: {', '.join(CATEGORIES)})")
        if c == "cache":
            items += [{"cat": c, "path": p, "size": _size(p)} for p in _old_files(home / ".cache", 7, deadline)]
        elif c == "trash":
            t = home / ".local/share/Trash"
            items += [{"cat": c, "path": p, "size": _size(p)} for p in (t / "files").glob("*")] if (t / "files").exists() else []
        elif c == "pycache":
            for dirpath, dirs, _ in os.walk(home, followlinks=False):
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".cache", ".local", ".pacman")]
                if time.time() > deadline:
                    break
                if os.path.basename(dirpath) == "__pycache__":
                    items.append({"cat": c, "path": Path(dirpath), "size": _size(Path(dirpath))})
        elif c == "screens":
            items += [{"cat": c, "path": p, "size": _size(p)} for p in _old_files(paths.sub("screens"), 7, deadline)]
        elif c == "downloads":
            items += [{"cat": c, "path": p, "size": _size(p)} for p in (home / "Downloads").glob("*")
                      if p.is_file() and not p.is_symlink() and p.stat().st_mtime < time.time() - 90 * 86400]
    return items


def run(categories: list[str] | None = None, apply: bool = False, home: Path | None = None) -> str:
    cats = categories or ["cache", "trash", "pycache", "screens"]
    items = plan(cats, home)
    by = {}
    for it in items:
        d = by.setdefault(it["cat"], [0, 0])
        d[0] += 1
        d[1] += it["size"]
    total = sum(v[1] for v in by.values())
    if not apply:
        body = "\n".join(f"  {human_bytes(v[1]):>9}  {c}: {v[0]} item(s)" for c, v in sorted(by.items(), key=lambda x: -x[1][1])) or "  nothing to clean in these categories"
        extra = ("  'downloads' (not included unless you ask) = files untouched for 90+ days, moved to recoverable trash\n"
                 "  System level (needs sudo - run through the terminal so you can approve): sudo apt clean ; sudo journalctl --vacuum-time=14d")
        return f"PREVIEW - nothing was changed. Could free about {human_bytes(total)}:\n{body}\n{extra}\nTo do it: cleanup.run with apply=true (you'll be asked to approve)."
    freed = 0
    errors = 0
    trash = paths.sub("trash") / time.strftime("cleanup-%Y%m%d-%H%M%S")
    for it in items:
        p = it["path"]
        try:
            if it["cat"] == "downloads":
                trash.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(trash / p.name))
            elif p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink()
            freed += it["size"]
        except OSError:
            errors += 1
    if home is None:                                   # tidy now-empty cache folders
        for dirpath, dirs, files in os.walk(Path.home() / ".cache", topdown=False):
            try:
                if not os.listdir(dirpath) and dirpath != str(Path.home() / ".cache"):
                    os.rmdir(dirpath)
            except OSError:
                pass
    return f"Cleaned {len(items) - errors} item(s), freed about {human_bytes(freed)}" + (f" ({errors} could not be removed)" if errors else "") + \
        (f". Moved downloads are in {trash} (recoverable)." if "downloads" in cats else ".")

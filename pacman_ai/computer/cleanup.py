"""PC cleanup on Windows. Default is a PREVIEW (nothing changes). Applying needs your approval (HIGH risk tool).

  cache     files older than 7 days in your Temp folder (Windows and apps rebuild them; files in use are skipped)
  trash     empty the Recycle Bin (PERMANENT - the preview says so)
  pycache   Python __pycache__ folders under your user folder (rebuilt automatically)
  screens   Pakman's own screenshots older than 7 days
  downloads files in Downloads untouched for 90+ days - only when you ask - moved to the Recycle Bin (restorable)

Windows Update leftovers and other system files need Windows' own tool: Settings > System > Storage > Cleanup recommendations."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .. import paths
from ..util import human_bytes

CATEGORIES = ("cache", "trash", "pycache", "screens", "downloads")
_SKIP = {".git", "node_modules", "AppData", ".venv", "venv"}


def _size(p: Path) -> int:
    try:
        return p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())
    except OSError:
        return 0


def _old_files(root: Path, days: float, deadline: float):
    cutoff = time.time() - days * 86400
    for dirpath, _dirs, files in os.walk(root, followlinks=False):
        if time.time() > deadline:
            return
        for f in files:
            p = Path(dirpath) / f
            try:
                if not p.is_symlink() and max(p.stat().st_mtime, p.stat().st_atime) < cutoff:
                    yield p
            except OSError:
                continue


def temp_dir() -> Path:
    import tempfile
    return Path(os.environ.get("TEMP") or tempfile.gettempdir())


def recycle_bin_size() -> tuple[int, int]:
    from .diskusage import recycle_bin
    return recycle_bin()


def plan(categories: list[str], home: Path | None = None) -> list[dict]:
    home = home or Path.home()
    deadline = time.time() + 25
    items = []
    for c in categories:
        if c not in CATEGORIES:
            raise ValueError(f"unknown category '{c}' (choose from: {', '.join(CATEGORIES)})")
        if c == "cache":
            items += [{"cat": c, "path": p, "size": _size(p)} for p in _old_files(temp_dir(), 7, deadline)]
        elif c == "trash":
            size, n = recycle_bin_size()
            if n:
                items.append({"cat": c, "path": None, "size": size, "count": n})
        elif c == "pycache":
            for dirpath, dirs, _ in os.walk(home, followlinks=False):
                dirs[:] = [d for d in dirs if d not in _SKIP]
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


def _empty_recycle_bin() -> bool:
    import ctypes
    flags = 0x1 | 0x2 | 0x4                     # SHERB_NOCONFIRMATION | NOPROGRESSUI | NOSOUND (you already approved in Pakman)
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags) == 0


def run(categories: list[str] | None = None, apply: bool = False, home: Path | None = None, recycle=None, empty_bin=None) -> str:
    cats = categories or ["cache", "pycache", "screens"]
    items = plan(cats, home)
    by: dict = {}
    for it in items:
        d = by.setdefault(it["cat"], [0, 0])
        d[0] += it.get("count", 1)
        d[1] += it["size"]
    total = sum(v[1] for v in by.values())
    if not apply:
        body = "\n".join(f"  {human_bytes(v[1]):>9}  {c}: {v[0]} item(s)" + ("  (PERMANENT: emptying the Recycle Bin can't be undone)" if c == "trash" else "")
                         for c, v in sorted(by.items(), key=lambda x: -x[1][1])) or "  nothing to clean in these categories"
        extra = ("  Not included unless you ask: 'trash' (empty the Recycle Bin, permanent) and 'downloads' (files untouched for 90+ days, "
                 "moved to the Recycle Bin)\n  Windows Update leftovers: Settings > System > Storage > Cleanup recommendations")
        return f"PREVIEW - nothing was changed. Could free about {human_bytes(total)}:\n{body}\n{extra}\nTo do it: cleanup.run with apply=true (you'll be asked to approve)."
    freed = errors = 0
    to_recycle = [str(it["path"]) for it in items if it["cat"] == "downloads"]
    notes = []
    for it in items:
        p = it["path"]
        if it["cat"] == "downloads":
            continue
        try:
            if it["cat"] == "trash":
                if not (empty_bin or _empty_recycle_bin)():
                    raise OSError("Windows wouldn't empty the Recycle Bin")
            elif p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            else:
                p.unlink()
            freed += it["size"]
        except OSError:
            errors += 1                                  # a temp file still in use: skipped, that's normal
    if to_recycle:
        if recycle is None:
            from ..winapp.storage_win import Storage
            recycle = Storage().recycle
        from ..winapp.storage_win import MAX_RECYCLE
        for i in range(0, len(to_recycle), MAX_RECYCLE):             # the Recycle Bin mover takes a limited batch per call
            notes.append(recycle(to_recycle[i:i + MAX_RECYCLE]))
    msg = f"Cleaned {len(items) - errors - len(to_recycle)} item(s), freed about {human_bytes(freed)}" + \
        (f" ({errors} in use or protected, skipped)" if errors else "") + "."
    return "\n".join([msg] + notes)

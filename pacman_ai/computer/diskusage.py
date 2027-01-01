"""Disk usage analysis and a safe, READ-ONLY cleanup report (it tells you what could be cleaned; deleting still goes through the
normal approval flow)."""
from __future__ import annotations

import os
import time
from pathlib import Path

from ..util import human_bytes
from ..paths import expand as _expand


def dir_size(path: Path, deadline: float) -> int:
    total = 0
    stack = [str(path)]
    while stack and time.time() < deadline:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def top(path: str = "~", n: int = 12, seconds: float = 20.0) -> str:
    root = Path(_expand(path))
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    deadline = time.time() + seconds
    rows = []
    try:
        for e in os.scandir(root):
            try:
                if e.is_symlink():
                    continue
                size = dir_size(Path(e.path), deadline) if e.is_dir(follow_symlinks=False) else e.stat(follow_symlinks=False).st_size
                rows.append((size, e.name + ("/" if e.is_dir(follow_symlinks=False) else "")))
            except OSError:
                continue
    except PermissionError:
        raise PermissionError(f"can't read {root}")
    rows.sort(reverse=True)
    note = "  (stopped early - folder is huge; sizes are lower bounds)" if time.time() >= deadline else ""
    return f"Biggest items in {root}:\n" + "\n".join(f"{human_bytes(s):>9}  {name}" for s, name in rows[:n]) + note


def recycle_bin() -> tuple[int, int]:
    """(bytes, items) in the Recycle Bin on all drives (shell32 SHQueryRecycleBinW). (0, 0) if Windows won't say."""
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
    try:
        info = Info()
        info.cbSize = ctypes.sizeof(Info)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
            return 0, 0
        return int(info.i64Size), int(info.i64NumItems)
    except (AttributeError, OSError):
        return 0, 0


def cleanup_places(env=None, home: Path | None = None) -> list[tuple[str, Path]]:
    """The usual space hogs on a Windows PC (label, folder). Pure: tests pass their own environment."""
    env = os.environ if env is None else env
    home = home or Path.home()
    local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
    windir = Path(env.get("WINDIR") or "C:\\Windows")
    from .. import paths
    return [("your Temp folder (safe to clear; files in use are skipped)", Path(env.get("TEMP") or local / "Temp")),
            ("Edge cache (Edge rebuilds it)", local / "Microsoft" / "Edge" / "User Data" / "Default" / "Cache"),
            ("Chrome cache (Chrome rebuilds it)", local / "Google" / "Chrome" / "User Data" / "Default" / "Cache"),
            ("Firefox cache", local / "Mozilla" / "Firefox" / "Profiles"),
            ("crash dumps (only useful for debugging)", local / "CrashDumps"),
            ("Windows Update downloads (Settings > System > Storage > Cleanup recommendations clears these)", windir / "SoftwareDistribution" / "Download"),
            ("Pakman's own screenshots", paths.sub("screens"))]


def cleanup_report() -> str:
    """Windows cleanup PROPOSAL (temp files, old downloads, Recycle Bin, large files). Nothing is deleted."""
    from ..winapp.storage_win import Storage
    return Storage().proposal()

"""Disk usage analysis and a safe, READ-ONLY cleanup report (it tells you what could be cleaned; deleting still goes through the
normal approval flow)."""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from ..util import human_bytes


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
    root = Path(os.path.expanduser(path))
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
    home = Path.home()
    deadline = time.time() + 25
    cands = []
    for label, p in cleanup_places(home=home):
        try:
            if p.exists():
                cands.append((dir_size(p, deadline), label))
        except OSError:
            continue
    rb, items = recycle_bin()
    if rb:
        cands.append((rb, f"Recycle Bin ({items} item{'s' if items != 1 else ''}; empty it from the desktop icon)"))
    dl = home / "Downloads"
    if dl.is_dir():
        cutoff = time.time() - 90 * 86400
        old = [f for f in dl.iterdir() if f.is_file() and f.stat().st_mtime < cutoff]
        if old:
            cands.append((sum(f.stat().st_size for f in old), f"{len(old)} files in Downloads untouched for 90+ days"))
    cands = [c for c in cands if c[0] > 0]
    cands.sort(reverse=True)
    du = shutil.disk_usage(home.anchor or os.sep)                   # the drive your profile is on (C:\\ on a normal PC)
    head = f"Windows drive: {human_bytes(du.used)} used of {human_bytes(du.total)} ({du.used * 100 // du.total}%), {human_bytes(du.free)} free."
    body = "\n".join(f"{human_bytes(s):>9}  {l}" for s, l in cands) or "nothing obvious to clean."
    return head + "\nCleanup candidates (nothing has been deleted):\n" + body + "\nTip: Settings > System > Storage > Storage Sense can do this automatically."

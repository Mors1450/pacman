"""Disk usage analysis and a safe, READ-ONLY cleanup report (it tells you what could be cleaned; deleting still goes through the
normal approval flow)."""
from __future__ import annotations

import os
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


def cleanup_report() -> str:
    """Windows cleanup PROPOSAL (temp files, old downloads, Recycle Bin, large files). Nothing is deleted."""
    from ..winapp.storage_win import Storage
    return Storage().proposal()

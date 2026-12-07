"""Disk usage analysis and a safe, READ-ONLY cleanup report (it tells you what could be cleaned; deleting still goes through the
normal approval flow)."""
from __future__ import annotations

import os
import shutil
import subprocess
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
    home = Path.home()
    deadline = time.time() + 25
    cands = []
    for label, p in (("~/.cache (app caches - safe to clear, apps rebuild them)", home / ".cache"),
                     ("Trash", home / ".local/share/Trash"),
                     ("Pakman's own screenshots", home / ".pacman/screens"),
                     ("apt package cache (sudo apt clean)", Path("/var/cache/apt/archives"))):
        if p.exists():
            cands.append((dir_size(p, deadline), label))
    dl = home / "Downloads"
    if dl.is_dir():
        cutoff = time.time() - 90 * 86400
        old = [f for f in dl.iterdir() if f.is_file() and f.stat().st_mtime < cutoff]
        if old:
            cands.append((sum(f.stat().st_size for f in old), f"{len(old)} files in ~/Downloads untouched for 90+ days"))
    if shutil.which("journalctl"):
        r = subprocess.run(["journalctl", "--disk-usage"], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            cands.append((0, "systemd journal: " + r.stdout.strip().split("take up")[-1].strip(" .") + " (sudo journalctl --vacuum-time=14d)"))
    cands.sort(reverse=True)
    du = shutil.disk_usage("/")
    head = f"Disk: {human_bytes(du.used)} used of {human_bytes(du.total)} ({du.used * 100 // du.total}%), {human_bytes(du.free)} free."
    body = "\n".join(f"{human_bytes(s):>9}  {l}" if s else f"{'':>9}  {l}" for s, l in cands) or "nothing obvious to clean."
    return head + "\nCleanup candidates (nothing has been deleted):\n" + body

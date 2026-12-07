"""Filesystem locations. Everything Pakman stores lives under ~/.pacman (or $PACMAN_HOME)."""
from __future__ import annotations

import os
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PKG_DIR.parent


def default_home() -> Path:
    from . import compat
    if compat.IS_WIN:                                    # legacy %APPDATA%\\PacMan data: survives upgrades unchanged
        return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "PacMan"
    return Path.home() / ".pacman"


def home() -> Path:
    h = Path(os.environ.get("PACMAN_HOME") or default_home())
    h.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(h, 0o700)
    except OSError:
        pass
    return h


def frozen() -> bool:
    import sys
    return bool(getattr(sys, "frozen", False))


def source_root() -> Path:
    """Folder holding the editable .py source of Pakman's package (the packaged app ships a copy next to the exe)."""
    if frozen():
        import sys
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "src" / "pacman_ai"
    return PKG_DIR


def overlay_root() -> Path:
    """Where improved modules are written in the packaged app (see overlay.py)."""
    return home() / "overlay"


def sub(*parts: str) -> Path:
    p = home().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def file(name: str) -> Path:
    return home() / name

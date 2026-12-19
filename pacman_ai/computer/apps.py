"""Applications and GUI control on Windows: launch apps (Start Menu shortcuts, known aliases, PATH), list/focus/close windows, and type,
press keys and click. Everything goes through winapp/desktop_win (Win32 + UI Automation)."""
from __future__ import annotations

from .terminal import clean_env


def _gui_env() -> dict:
    """Environment for programs Pakman starts: the user's environment with API keys, tokens and passwords removed."""
    return clean_env()


USER_FOLDERS = ("Desktop", "Documents", "Downloads", "OneDrive/Desktop", "OneDrive/Documents", "Pictures", "Music", "Videos")


def locate_file(name: str, home=None, max_depth: int = 4, max_entries: int = 20000) -> list[str]:
    """Files called exactly `name` (any case) in your usual folders - so "open budget.xlsx in excel" finds the real file.
    Bounded (depth and entries) so it stays quick on a big profile."""
    import os
    from pathlib import Path
    want = os.path.basename(str(name).strip().strip('"')).lower()
    if not want:
        return []
    home = Path(home) if home else Path.home()
    hits, seen = [], 0
    for sub in USER_FOLDERS:
        root = home / sub
        if not root.is_dir():
            continue
        base = len(root.parts)
        for dp, dirs, files in os.walk(root):
            seen += len(files)
            if len(Path(dp).parts) - base >= max_depth or seen > max_entries:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
            hits += [os.path.join(dp, f) for f in files if f.lower() == want]
    return sorted(dict.fromkeys(os.path.normcase(os.path.abspath(h)) for h in hits))


def open_app(name: str, args: str = "") -> str:
    from ..winapp import desktop_win
    return desktop_win.open_app(name, args)


def list_apps(query: str = "") -> str:
    from ..winapp import desktop_win
    return desktop_win.list_apps(query)


def list_windows() -> str:
    from ..winapp import desktop_win
    return desktop_win.list_windows()


def focus(title: str) -> str:
    from ..winapp import desktop_win
    return desktop_win.focus(title)


def close(title: str) -> str:
    from ..winapp import desktop_win
    return desktop_win.close(title)


def type_text(text: str, delay_ms: int = 15) -> str:
    from ..winapp import desktop_win
    return desktop_win.type_text(text, delay_ms)


def foreground_is_browser() -> tuple[bool, str]:
    from ..winapp import desktop_win
    return desktop_win.foreground_is_browser()


def press_key(combo: str) -> str:
    from ..winapp import desktop_win
    return desktop_win.press_key(combo)


def click(x: int, y: int, button: int = 1) -> str:
    from ..winapp import desktop_win
    return desktop_win.click(x, y, button)


"""Applications and GUI control on Windows: launch apps (Start Menu shortcuts, known aliases, PATH), list/focus/close windows, and type,
press keys and click. Everything goes through winapp/desktop_win (Win32 + UI Automation)."""
from __future__ import annotations

from .terminal import clean_env


def _gui_env() -> dict:
    """Environment for programs Pakman starts: the user's environment with API keys, tokens and passwords removed."""
    return clean_env()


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


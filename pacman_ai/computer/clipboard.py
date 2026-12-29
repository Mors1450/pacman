"""Windows clipboard access and user-idle detection for PakMan."""
from __future__ import annotations

import os


def _require_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("PakMan clipboard integration is supported on Windows 10/11 only")


def get(max_chars: int = 8000) -> str:
    _require_windows()
    from ..winapp import desktop_win
    return desktop_win.clipboard_get(max_chars)


def selection(max_chars: int = 4000) -> str:
    """The highlighted text in the window you're working in, read through UI Automation (never via the clipboard); '' if none."""
    _require_windows()
    from ..winapp import selection as _sel
    return _sel.selected_text(max_chars)


def _win_idle() -> float:
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    try:
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(LASTINPUTINFO)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        user32.GetLastInputInfo.restype = ctypes.c_bool
        kernel32.GetTickCount.restype = ctypes.c_uint
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        now = int(kernel32.GetTickCount())
        elapsed = (now - int(info.dwTime)) & 0xFFFFFFFF
        return max(0.0, elapsed / 1000.0)
    except (AttributeError, OSError):
        return 0.0


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input; 0 when Windows cannot report it."""
    _require_windows()
    return _win_idle()


def set(text: str) -> str:
    _require_windows()
    from ..winapp import desktop_win
    return desktop_win.clipboard_set(text)

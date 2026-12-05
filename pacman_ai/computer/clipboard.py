"""Clipboard read/write (wl-clipboard on Wayland, xclip or xsel on X11)."""
from __future__ import annotations

import os
import shutil
import subprocess

from .apps import _gui_env


def _tools(write: bool) -> list[str]:
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return ["wl-copy"] if write else ["wl-paste", "--no-newline"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard"] + ([] if write else ["-o"])
    if shutil.which("xsel"):
        return ["xsel", "-b", "-i" if write else "-o"]
    raise RuntimeError("no clipboard tool found - install one: sudo apt install xclip  (Wayland: wl-clipboard)")


def get(max_chars: int = 8000) -> str:
    if os.name == "nt":
        from ..winapp import desktop_win
        return desktop_win.clipboard_get(max_chars)
    r = subprocess.run(_tools(False), capture_output=True, text=True, env=_gui_env(), timeout=10)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "clipboard is empty")
    return r.stdout[:max_chars]


def selection(max_chars: int = 4000) -> str:
    if os.name == "nt":
        return ""                                  # Windows has no "highlighted text" selection buffer
    """The text currently HIGHLIGHTED in any program (the 'primary selection'), without needing to copy it. '' if none or unsupported."""
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        cmd = ["wl-paste", "--primary", "--no-newline"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "primary", "-o"]
    elif shutil.which("xsel"):
        cmd = ["xsel", "-p", "-o"]
    else:
        return ""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=_gui_env(), timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout[:max_chars] if r.returncode == 0 else ""


def _win_idle() -> float:
    import ctypes

    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_ulong)]
    try:
        li = LII()
        li.cbSize = ctypes.sizeof(LII)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li))
        return max(0.0, (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0)
    except Exception:  # noqa: BLE001
        return 0.0


def idle_seconds() -> float:
    """How long since you last touched the keyboard/mouse (needs xprintidle); 0 if unknown, so tracking never stops by mistake."""
    if os.name == "nt":
        return _win_idle()
    if not shutil.which("xprintidle"):
        return 0.0
    try:
        r = subprocess.run(["xprintidle"], capture_output=True, text=True, env=_gui_env(), timeout=3)
        return int(r.stdout.strip() or 0) / 1000.0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def set(text: str) -> str:
    if os.name == "nt":
        from ..winapp import desktop_win
        return desktop_win.clipboard_set(text)
    p = subprocess.Popen(_tools(True), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=_gui_env(), start_new_session=True)
    p.stdin.write(text.encode())
    p.stdin.close()                       # xclip keeps serving the selection in the background
    return f"copied {len(text)} characters to the clipboard"

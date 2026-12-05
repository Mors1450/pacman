"""Mouse and window helpers beyond a simple click (X11 via xdotool): move, double/right click, drag, scroll,
cursor position, screen size and the active window title."""
from __future__ import annotations

import re
import shutil
import subprocess

from .apps import _gui_env, _need


def _xdo(*args: str, timeout: int = 15) -> str:
    if not shutil.which("xdotool"):
        raise RuntimeError(_need("xdotool") + " (mouse control needs X11; on Wayland switch to an X11/Xorg session)")
    r = subprocess.run(["xdotool", *args], capture_output=True, text=True, env=_gui_env(), timeout=timeout)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "xdotool failed")
    return r.stdout.strip()


def _xy(x, y) -> tuple[int, int]:
    x, y = int(float(x)), int(float(y))
    w, h = screen_size()
    if not (0 <= x < w and 0 <= y < h):
        raise ValueError(f"({x},{y}) is off screen (screen is {w}x{h})")
    return x, y


def screen_size() -> tuple[int, int]:
    out = _xdo("getdisplaygeometry")
    w, h = out.split()
    return int(w), int(h)


def position() -> str:
    out = _xdo("getmouselocation")
    m = re.search(r"x:(\d+) y:(\d+)", out)
    return f"mouse at ({m.group(1)}, {m.group(2)})" if m else out


def move(x, y) -> str:
    x, y = _xy(x, y)
    _xdo("mousemove", str(x), str(y))
    return f"moved mouse to ({x}, {y})"


def click(x, y, button: int = 1, double: bool = False) -> str:
    x, y = _xy(x, y)
    button = int(button)
    if button not in (1, 2, 3):
        raise ValueError("button must be 1 (left), 2 (middle) or 3 (right)")
    _xdo("mousemove", str(x), str(y), "click", *(["--repeat", "2", "--delay", "80"] if double else []), str(button))
    return f"{'double-' if double else ''}clicked {['left', 'middle', 'right'][button - 1]} at ({x}, {y})"


def drag(x1, y1, x2, y2) -> str:
    x1, y1 = _xy(x1, y1)
    x2, y2 = _xy(x2, y2)
    _xdo("mousemove", str(x1), str(y1), "mousedown", "1", "mousemove", str(x2), str(y2), "mouseup", "1")
    return f"dragged ({x1},{y1}) -> ({x2},{y2})"


def scroll(direction: str = "down", amount: int = 3) -> str:
    direction = direction.lower()
    if direction not in ("up", "down"):
        raise ValueError("direction must be up or down")
    amount = max(1, min(int(amount), 30))
    _xdo("click", "--repeat", str(amount), "--delay", "40", "4" if direction == "up" else "5")
    return f"scrolled {direction} {amount}"


def active_window_class() -> str:
    """The program name of the window in front ('firefox', 'konsole'...). '' if unknown."""
    try:
        return _xdo("getactivewindow", "getwindowclassname")
    except RuntimeError:
        return ""


def active_window_title() -> str:
    try:
        return _xdo("getactivewindow", "getwindowname")
    except RuntimeError:
        return ""

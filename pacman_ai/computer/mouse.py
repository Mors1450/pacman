"""Mouse and window helpers beyond a simple click (X11 via xdotool): move, double/right click, drag, scroll,
cursor position, screen size and the active window title."""
from __future__ import annotations

import re
import shutil
import subprocess

from ..compat import IS_WIN
from .apps import _gui_env, _need


# ---- Windows: the same functions through user32 (no xdotool there). Coordinates are real screen pixels, so the process is made DPI-aware once.
_dpi_done = False


def _u32():
    global _dpi_done
    import ctypes
    u = ctypes.windll.user32
    if not _dpi_done:
        _dpi_done = True
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            try:
                u.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass
    return u


def _win_bounds() -> tuple[int, int, int, int]:
    """Virtual desktop bounds across all monitors, including monitors left/above the primary."""
    u = _u32()
    return (int(u.GetSystemMetrics(76)), int(u.GetSystemMetrics(77)),
            int(u.GetSystemMetrics(78)), int(u.GetSystemMetrics(79)))


def _win_size() -> tuple[int, int]:
    _, _, w, h = _win_bounds()
    return w, h


def _win_pos() -> tuple[int, int]:
    import ctypes
    from ctypes import wintypes
    pt = wintypes.POINT()
    _u32().GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


_DOWN = {1: 0x2, 2: 0x20, 3: 0x8}
_UP = {1: 0x4, 2: 0x40, 3: 0x10}


def _win_click(x: int, y: int, button: int, double: bool) -> None:
    import time
    u = _u32()
    u.SetCursorPos(x, y)
    for _ in range(2 if double else 1):
        u.mouse_event(_DOWN[button], 0, 0, 0, 0)
        u.mouse_event(_UP[button], 0, 0, 0, 0)
        if double:
            time.sleep(0.06)


def _win_drag(x1: int, y1: int, x2: int, y2: int) -> None:
    import time
    u = _u32()
    u.SetCursorPos(x1, y1)
    u.mouse_event(0x2, 0, 0, 0, 0)
    steps = 12
    for i in range(1, steps + 1):
        u.SetCursorPos(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
        time.sleep(0.01)
    u.mouse_event(0x4, 0, 0, 0, 0)


def _win_scroll(direction: str, amount: int) -> None:
    _u32().mouse_event(0x800, 0, 0, (120 if direction == "up" else -120) * amount & 0xFFFFFFFF, 0)


def _win_active_title() -> str:
    import ctypes
    u = _u32()
    h = u.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(512)
    u.GetWindowTextW(h, buf, 512)
    return buf.value


def _xdo(*args: str, timeout: int = 15) -> str:
    if not shutil.which("xdotool"):
        raise RuntimeError(_need("xdotool") + " (mouse control needs X11; on Wayland switch to an X11/Xorg session)")
    r = subprocess.run(["xdotool", *args], capture_output=True, text=True, env=_gui_env(), timeout=timeout)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "xdotool failed")
    return r.stdout.strip()


def _xy(x, y) -> tuple[int, int]:
    x, y = int(float(x)), int(float(y))
    if IS_WIN:
        left, top, w, h = _win_bounds()
        inside = left <= x < left + w and top <= y < top + h
    else:
        w, h = screen_size()
        left = top = 0
        inside = 0 <= x < w and 0 <= y < h
    if not inside:
        raise ValueError(f"({x},{y}) is off screen (desktop bounds: {left},{top} {w}x{h})")
    return x, y


def screen_size() -> tuple[int, int]:
    if IS_WIN:
        return _win_size()
    out = _xdo("getdisplaygeometry")
    w, h = out.split()
    return int(w), int(h)


def screen_origin() -> tuple[int, int]:
    """Top-left desktop coordinate represented by pixel (0, 0) in a full-desktop screenshot."""
    if IS_WIN:
        left, top, _, _ = _win_bounds()
        return left, top
    return 0, 0


def position() -> str:
    if IS_WIN:
        x, y = _win_pos()
        return f"mouse at ({x}, {y})"
    out = _xdo("getmouselocation")
    m = re.search(r"x:(\d+) y:(\d+)", out)
    return f"mouse at ({m.group(1)}, {m.group(2)})" if m else out


def move(x, y) -> str:
    x, y = _xy(x, y)
    if IS_WIN:
        _u32().SetCursorPos(x, y)
        return f"moved mouse to ({x}, {y})"
    _xdo("mousemove", str(x), str(y))
    return f"moved mouse to ({x}, {y})"


def click(x, y, button: int = 1, double: bool = False) -> str:
    x, y = _xy(x, y)
    button = int(button)
    if button not in (1, 2, 3):
        raise ValueError("button must be 1 (left), 2 (middle) or 3 (right)")
    if IS_WIN:
        _win_click(x, y, button, bool(double))
        return f"{'double-' if double else ''}clicked {['left', 'middle', 'right'][button - 1]} at ({x}, {y})"
    _xdo("mousemove", str(x), str(y), "click", *(["--repeat", "2", "--delay", "80"] if double else []), str(button))
    return f"{'double-' if double else ''}clicked {['left', 'middle', 'right'][button - 1]} at ({x}, {y})"


def drag(x1, y1, x2, y2) -> str:
    x1, y1 = _xy(x1, y1)
    x2, y2 = _xy(x2, y2)
    if IS_WIN:
        _win_drag(x1, y1, x2, y2)
        return f"dragged ({x1},{y1}) -> ({x2},{y2})"
    _xdo("mousemove", str(x1), str(y1), "mousedown", "1", "mousemove", str(x2), str(y2), "mouseup", "1")
    return f"dragged ({x1},{y1}) -> ({x2},{y2})"


def scroll(direction: str = "down", amount: int = 3) -> str:
    direction = direction.lower()
    if direction not in ("up", "down"):
        raise ValueError("direction must be up or down")
    amount = max(1, min(int(amount), 30))
    if IS_WIN:
        _win_scroll(direction, amount)
        return f"scrolled {direction} {amount}"
    _xdo("click", "--repeat", str(amount), "--delay", "40", "4" if direction == "up" else "5")
    return f"scrolled {direction} {amount}"


def active_window_class() -> str:
    """The program name of the window in front ('firefox', 'konsole'...). '' if unknown."""
    if IS_WIN:
        return _win_active_title().split(" - ")[-1].strip().lower()
    try:
        return _xdo("getactivewindow", "getwindowclassname")
    except RuntimeError:
        return ""


def active_window_title() -> str:
    if IS_WIN:
        return _win_active_title()
    try:
        return _xdo("getactivewindow", "getwindowname")
    except RuntimeError:
        return ""

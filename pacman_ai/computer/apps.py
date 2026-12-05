"""Applications and GUI control: launch apps (via .desktop entries or PATH), list/focus/close windows,
and drive keyboard/mouse with xdotool (X11) or ydotool (Wayland)."""
from __future__ import annotations

import difflib
import glob
import os
import re
import shlex
import shutil
import subprocess

from ..compat import IS_WIN
from .terminal import clean_env

APP_DIRS = ["/usr/share/applications", "/usr/local/share/applications", os.path.expanduser("~/.local/share/applications"),
            "/var/lib/flatpak/exports/share/applications", "/var/lib/snapd/desktop/applications"]


def _desktop_entries() -> dict[str, dict]:
    entries: dict[str, dict] = {}
    for d in APP_DIRS:
        for f in glob.glob(os.path.join(d, "*.desktop")):
            name = exec_ = None
            nodisplay = False
            try:
                for line in open(f, errors="ignore", encoding="utf-8"):
                    if line.startswith("Name=") and not name:
                        name = line.split("=", 1)[1].strip()
                    elif line.startswith("Exec=") and not exec_:
                        exec_ = line.split("=", 1)[1].strip()
                    elif line.startswith("NoDisplay=true"):
                        nodisplay = True
            except OSError:
                continue
            if name and exec_ and not nodisplay:
                entries[name.lower()] = {"name": name, "exec": re.sub(r"\s%[A-Za-z]", "", exec_), "file": f}
    return entries


def _need(tool: str, pkg: str | None = None) -> str:
    return f"'{tool}' is not installed (sudo apt install {pkg or tool})"


def _gui_env() -> dict:
    env = clean_env()
    for k in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        if k in os.environ:
            env[k] = os.environ[k]
    env.setdefault("DISPLAY", ":0")
    return env


def open_app(name: str, args: str = "") -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.open_app(name, args)
    key = name.strip().lower()
    entries = _desktop_entries()
    cmd = None
    if key in entries:
        cmd = shlex.split(entries[key]["exec"])
    else:
        matches = [e for k, e in entries.items() if key in k]
        if len(matches) >= 1:
            cmd = shlex.split(sorted(matches, key=lambda e: len(e["name"]))[0]["exec"])
    if cmd is None and shutil.which(key.split()[0]):
        cmd = shlex.split(key)
    if cmd is None:
        close = difflib.get_close_matches(key, list(entries), n=3, cutoff=0.5)
        hint = f" Did you mean: {', '.join(entries[c]['name'] for c in close)}?" if close else ""
        raise FileNotFoundError(f"couldn't find an app called '{name}'.{hint}")
    if args:
        cmd += shlex.split(args)
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env=_gui_env())
    return f"launched {' '.join(cmd[:3])}"


def list_apps(query: str = "") -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.list_apps(query)
    names = sorted(e["name"] for e in _desktop_entries().values())
    if query:
        names = [n for n in names if query.lower() in n.lower()]
    return "\n".join(names[:80]) or "no matching applications"


def list_windows() -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.list_windows()
    if shutil.which("wmctrl"):
        r = subprocess.run(["wmctrl", "-l"], capture_output=True, text=True, env=_gui_env())
        return r.stdout.strip() or "no windows"
    if shutil.which("xdotool"):
        r = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", ".", "getwindowname", "%@"], capture_output=True,
                           text=True, env=_gui_env())
        return r.stdout.strip() or "no windows"
    raise RuntimeError(_need("wmctrl"))


def focus(title: str) -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.focus(title)
    if shutil.which("wmctrl"):
        r = subprocess.run(["wmctrl", "-a", title], capture_output=True, text=True, env=_gui_env())
        if r.returncode:
            raise RuntimeError(f"no window matching '{title}'")
        return f"focused '{title}'"
    raise RuntimeError(_need("wmctrl"))


def close(title: str) -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.close(title)
    if shutil.which("wmctrl"):
        r = subprocess.run(["wmctrl", "-c", title], capture_output=True, text=True, env=_gui_env())
        if r.returncode:
            raise RuntimeError(f"no window matching '{title}'")
        return f"asked '{title}' to close"
    raise RuntimeError(_need("wmctrl"))


def _input_tool() -> str:
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("ydotool"):
        return "ydotool"
    if shutil.which("xdotool"):
        return "xdotool"
    raise RuntimeError(_need("xdotool") + (" (on Wayland use ydotool)" if os.environ.get("WAYLAND_DISPLAY") else ""))


def type_text(text: str, delay_ms: int = 15) -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.type_text(text, delay_ms)
    tool = _input_tool()
    cmd = ["xdotool", "type", "--delay", str(delay_ms), "--", text] if tool == "xdotool" else ["ydotool", "type", text]
    subprocess.run(cmd, check=True, env=_gui_env(), timeout=60)
    return f"typed {len(text)} characters"


def press_key(combo: str) -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.press_key(combo)
    tool = _input_tool()
    if tool == "xdotool":
        subprocess.run(["xdotool", "key", combo], check=True, env=_gui_env(), timeout=15)
    else:
        raise RuntimeError("key combos need xdotool (X11)")
    return f"pressed {combo}"


def click(x: int, y: int, button: int = 1) -> str:
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.click(x, y, button)
    if _input_tool() != "xdotool":
        raise RuntimeError("mouse control needs xdotool (X11)")
    subprocess.run(["xdotool", "mousemove", str(int(x)), str(int(y)), "click", str(int(button))],
                   check=True, env=_gui_env(), timeout=15)
    return f"clicked ({x}, {y})"

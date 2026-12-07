"""Desk control: app nicknames, opening several apps / files / folders, window layout (snap, maximize, minimize, fullscreen, workspaces),
and system switches (brightness, Wi-Fi, Bluetooth, lock, screen off, power). Everything uses argument LISTS (never a shell string), so odd
characters in a name can't turn into commands. Power actions (suspend/reboot/shutdown) are HIGH risk, so they always ask you."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..compat import IS_WIN
from .apps import _gui_env, _need, open_app

FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures", "music": "Music", "videos": "Videos", "home": ""}


def _run(argv: list[str], timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_gui_env())


def _need_tool(*names: str) -> str:
    for n in names:
        if shutil.which(n):
            return n
    raise RuntimeError(_need(names[0]))


# ------------------------------------------------------------------ nicknames
class Aliases:
    def __init__(self, db):
        self.db = db
        db.script("CREATE TABLE IF NOT EXISTS app_aliases(alias TEXT PRIMARY KEY, target TEXT);")

    @staticmethod
    def norm(a: str) -> str:
        return re.sub(r"^(?:my|the)\s+", "", re.sub(r"\s+", " ", a.strip().lower()))[:40]

    def set(self, alias: str, target: str) -> str:
        a = self.norm(alias)
        if not a or not target.strip():
            raise ValueError("need a nickname and an app")
        self.db.run("INSERT INTO app_aliases(alias,target) VALUES(?,?) ON CONFLICT(alias) DO UPDATE SET target=?", (a, target.strip()[:100], target.strip()[:100]))
        return f"OK - '{a}' now means {target.strip()}. Say: open my {a}"

    def resolve(self, name: str) -> str:
        r = self.db.one("SELECT target FROM app_aliases WHERE alias=?", (self.norm(name),))
        return r["target"] if r else name

    def list(self) -> str:
        return "\n".join(f"{r['alias']} -> {r['target']}" for r in self.db.query("SELECT * FROM app_aliases ORDER BY alias")) or "No nicknames yet. Example: alias.set alias='editor' app='code'"

    def delete(self, alias: str) -> str:
        return "removed" if self.db.run("DELETE FROM app_aliases WHERE alias=?", (self.norm(alias),)) else "no such nickname"


def open_many(names: str, aliases: Aliases | None = None) -> str:
    parts = [p.strip() for p in re.split(r",|\band\b|;", names) if p.strip()][:8]
    if not parts:
        raise ValueError("which apps?")
    out = []
    for p in parts:
        try:
            out.append(open_app(aliases.resolve(p) if aliases else p))
        except Exception as e:  # noqa: BLE001
            out.append(f"{p}: {e}")
    return "\n".join(out)


def open_path(path: str) -> str:
    """Open a file or folder with the default app. Folder keywords: downloads, documents, desktop, pictures, music, videos, home."""
    key = path.strip().lower().rstrip("/")
    p = Path.home() / FOLDERS[key] if key in FOLDERS else Path(os.path.expanduser(path))
    if not p.exists():
        raise FileNotFoundError(f"{p} doesn't exist")
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.open_path(p)
    opener = _need_tool("xdg-open")
    subprocess.Popen([opener, str(p)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=_gui_env())
    return f"opened {p}"


def open_with(path: str, app: str) -> str:
    p = Path(os.path.expanduser(path))
    if not p.exists():
        raise FileNotFoundError(f"{p} doesn't exist")
    return open_app(app, str(p) if " " not in str(p) else f"'{p}'")


def running() -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.running()
    from . import apps, mouse
    win = apps.list_windows()
    act = mouse.active_window_title()
    return (f"Active window: {act}\n" if act else "") + "Open windows:\n" + win


# ------------------------------------------------------------------ window layout
def _screen() -> tuple[int, int]:
    r = _run([_need_tool("xdotool"), "getdisplaygeometry"])
    w, h = r.stdout.split()
    return int(w), int(h)


def window(action: str, title: str = "") -> str:
    """action: maximize | restore | minimize | fullscreen | left | right | top | bottom | center | close-others. title blank = the active window."""
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.window(action, title)
    wm = _need_tool("wmctrl")
    target = title.strip() or ":ACTIVE:"
    a = action.strip().lower().replace("full screen", "fullscreen").replace("snap ", "")
    if a in ("maximize", "maximise"):
        argv = [wm, "-r", target, "-b", "add,maximized_vert,maximized_horz"]
    elif a == "restore":
        argv = [wm, "-r", target, "-b", "remove,maximized_vert,maximized_horz,fullscreen"]
    elif a == "fullscreen":
        argv = [wm, "-r", target, "-b", "toggle,fullscreen"]
    elif a == "minimize":
        argv = [wm, "-r", target, "-b", "add,hidden"]
    elif a in ("left", "right", "top", "bottom", "center"):
        w, h = _screen()
        geo = {"left": (0, 0, w // 2, h), "right": (w // 2, 0, w // 2, h), "top": (0, 0, w, h // 2), "bottom": (0, h // 2, w, h // 2),
               "center": (w // 6, h // 6, w * 2 // 3, h * 2 // 3)}[a]
        _run([wm, "-r", target, "-b", "remove,maximized_vert,maximized_horz"])
        argv = [wm, "-r", target, "-e", "0," + ",".join(str(v) for v in geo)]
    else:
        raise ValueError("choose: maximize, restore, minimize, fullscreen, left, right, top, bottom, center")
    r = _run(argv)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or f"no window matching '{title}'")
    return f"{a} done" + (f" for '{title}'" if title else "")


def workspace(n: int) -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.workspace(n)
    n = int(n)
    if not 1 <= n <= 20:
        raise ValueError("workspace 1-20")
    r = _run([_need_tool("wmctrl"), "-s", str(n - 1)])
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or "couldn't switch workspace")
    return f"switched to workspace {n}"


def show_desktop() -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.show_desktop()
    _run([_need_tool("wmctrl"), "-k", "on"])
    return "showing the desktop"


# ------------------------------------------------------------------ system switches
def brightness(action: str, level: int = 50) -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.brightness(action, level)
    a = action.lower()
    if shutil.which("brightnessctl"):
        argv = {"up": ["brightnessctl", "set", "+10%"], "down": ["brightnessctl", "set", "10%-"]}.get(a) or ["brightnessctl", "set", f"{max(1, min(100, int(level)))}%"]
        r = _run(argv)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[:120] or "brightnessctl failed")
        return f"brightness {a}" + (f" {level}%" if a == "set" else "")
    if shutil.which("xrandr"):                                    # software dimming fallback (desktop monitors)
        out = _run(["xrandr", "--query"]).stdout
        m = re.search(r"^(\S+) connected", out, re.M)
        if not m:
            raise RuntimeError("no connected display found")
        cur = 1.0
        lvl = {"up": min(1.0, cur), "down": 0.7}.get(a, max(0.2, min(1.0, int(level) / 100)))
        _run(["xrandr", "--output", m.group(1), "--brightness", str(lvl)])
        return f"brightness set to about {int(lvl * 100)}% (software dimming)"
    raise RuntimeError(_need("brightnessctl"))


def _onoff(v) -> bool:
    s = str(v).strip().lower()
    if s in ("on", "true", "1", "yes", "enable"):
        return True
    if s in ("off", "false", "0", "no", "disable"):
        return False
    raise ValueError("say on or off")


def wifi(state) -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.wifi(_onoff(state))
    on = _onoff(state)
    r = _run([_need_tool("nmcli"), "radio", "wifi", "on" if on else "off"])
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120])
    return f"Wi-Fi {'on' if on else 'off'}"


def bluetooth(state) -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.bluetooth(_onoff(state))
    on = _onoff(state)
    r = _run([_need_tool("rfkill"), "unblock" if on else "block", "bluetooth"])
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or "rfkill failed (needs permission?)")
    return f"Bluetooth {'on' if on else 'off'}"


def lock() -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.lock()
    for argv in (["loginctl", "lock-session"], ["xdg-screensaver", "lock"], ["xflock4"], ["gnome-screensaver-command", "-l"]):
        if shutil.which(argv[0]) and _run(argv).returncode == 0:
            return "screen locked"
    raise RuntimeError("couldn't lock the screen (install xdg-utils or light-locker)")


def screen_off() -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.screen_off()
    _run([_need_tool("xset"), "dpms", "force", "off"])
    return "screen off (move the mouse to wake it)"


def media(action: str) -> str:
    a = {"play": "play", "resume": "play", "skip": "next", "pause": "pause", "toggle": "play-pause", "playpause": "play-pause", "next": "next", "previous": "previous", "prev": "previous", "stop": "stop"}.get(action.lower())
    if not a:
        raise ValueError("play, pause, toggle, next, previous or stop")
    if IS_WIN:
        from ..winapp import desktop_win
        if a in ("play", "pause", "stop"):
            return desktop_win.media_smart(a)
        return desktop_win.media(a)
    r = _run([_need_tool("playerctl"), a])
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or "no media player is running")
    return f"media: {a}"


def power(action: str) -> str:
    if IS_WIN:
        from ..winapp import control_win as cw
        return cw.power(action)
    a = action.lower()
    argv = {"suspend": ["systemctl", "suspend"], "sleep": ["systemctl", "suspend"], "reboot": ["systemctl", "reboot"], "restart": ["systemctl", "reboot"],
            "shutdown": ["systemctl", "poweroff"], "poweroff": ["systemctl", "poweroff"], "logout": ["loginctl", "terminate-user", os.environ.get("USER", "")]}.get(a)
    if not argv:
        raise ValueError("suspend, reboot, shutdown or logout")
    subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"{a} requested"


def kill_app(name: str) -> str:
    """Force-quit by exact process name (SIGTERM). Use app.close first for a polite close."""
    n = name.strip()
    if not re.fullmatch(r"[\w.+-]{2,40}", n) or n.lower().removesuffix(".exe") in ("systemd", "init", "sshd", "xorg", "python3", "python", "pythonw", "pacman-ai", "pacman", "explorer", "winlogon", "csrss", "lsass", "services", "svchost", "wininit", "smss", "dwm", "system", "powershell"):
        raise ValueError("refusing: give a plain application process name")
    if IS_WIN:
        r = _run(["taskkill", "/F", "/IM", n if n.lower().endswith(".exe") else n + ".exe"])
        return f"stopped {n}" if r.returncode == 0 else f"no running process named '{n}'"
    r = _run(["pkill", "-x", n])
    return f"stopped {n}" if r.returncode == 0 else f"no running process named '{n}'"


# ------------------------------------------------------------------ settings + volume
_SETTINGS_PAGES = {
    "system": "", "display": "display", "screen": "display", "sound": "sound",
    "audio": "sound", "bluetooth": "bluetooth", "network": "network",
    "wifi": "network-wifi", "wi-fi": "network-wifi", "personalization": "personalization",
    "appearance": "personalization", "apps": "appsfeatures", "installed apps": "appsfeatures",
    "updates": "windowsupdate", "windows update": "windowsupdate", "privacy": "privacy",
    "storage": "storagesense", "about": "about", "startup apps": "startupapps",
    "notifications": "notifications", "keyboard": "keyboard", "mouse": "mousetouchpad",
    "multitasking": "multitasking", "date and time": "dateandtime",
}


def settings(page: str = "system") -> str:
    """Open an allow-listed Windows Settings page, or the Linux desktop's settings center."""
    key = re.sub(r"\s+", " ", str(page or "system").strip().lower())
    if IS_WIN:
        target = _SETTINGS_PAGES.get(key)
        if target is None:
            raise ValueError("choose a Settings page: system, display, sound, Bluetooth, Wi-Fi, personalization, apps, updates, privacy, storage, notifications, keyboard or mouse")
        os.startfile("ms-settings:" + target)  # noqa: S606 - Windows Settings URI, fixed allow-list only
        return "Opened Windows Settings" + (f" — {key}" if target else "") + "."
    if key not in ("system", "display", "sound", "audio", "bluetooth", "network", "wifi", "personalization", "appearance", "keyboard", "mouse"):
        raise ValueError("that Settings page is not supported on this desktop")
    tool = _need_tool("gnome-control-center", "xfce4-settings-manager")
    argv = [tool] + ([{"audio": "sound", "appearance": "appearance"}.get(key, key)] if tool == "gnome-control-center" and key != "system" else [])
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env=_gui_env())
    return "Opened system settings" + (f" — {key}" if key != "system" else "") + "."


def volume(action: str, level: int = 50) -> str:
    """Adjust the default output volume, including set/mute/unmute."""
    a = str(action or "").strip().lower()
    if a not in ("up", "down", "mute", "unmute", "set"):
        raise ValueError("choose up, down, mute, unmute or set")
    level = max(0, min(100, int(level)))
    if IS_WIN:
        from ..winapp import desktop_win
        return desktop_win.volume(a, level)
    if shutil.which("pactl"):
        if a == "up":
            argv = ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"]
        elif a == "down":
            argv = ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"]
        elif a == "set":
            argv = ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{level}%"]
        else:
            argv = ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if a == "mute" else "0"]
    elif shutil.which("amixer"):
        if a == "up":
            argv = ["amixer", "sset", "Master", "5%+"]
        elif a == "down":
            argv = ["amixer", "sset", "Master", "5%-"]
        elif a == "set":
            argv = ["amixer", "sset", "Master", f"{level}%"]
        else:
            argv = ["amixer", "sset", "Master", "mute" if a == "mute" else "unmute"]
    else:
        raise RuntimeError("install pactl (PulseAudio/PipeWire) or amixer to control system volume")
    r = _run(argv)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:160] or "couldn't change system volume")
    return f"Volume {a}" + (f" to {level}%" if a == "set" else "") + "."

"""Desk control: app nicknames, opening several apps / files / folders, window layout (snap, maximize, minimize, fullscreen, workspaces),
and system switches (brightness, Wi-Fi, Bluetooth, lock, screen off, power). Everything uses argument LISTS (never a shell string), so odd
characters in a name can't turn into commands. Power actions (suspend/reboot/shutdown) are HIGH risk, so they always ask you."""
from __future__ import annotations

import os
import re
import time
import subprocess
from pathlib import Path

from .apps import _gui_env, open_app
from ..paths import expand as _expand

FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures", "music": "Music", "videos": "Videos", "home": ""}


def _run(argv: list[str], timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=_gui_env())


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


def folder_path(key: str) -> Path:
    """A folder keyword's real location: Windows' known folder (may be in OneDrive), or home for 'home'."""
    from ..paths import KNOWN_FOLDERS, known_folder
    key = str(key).strip().lower()
    return known_folder(key) if key in KNOWN_FOLDERS else Path.home() / FOLDERS[key]


def open_path(path: str) -> str:
    """Open a file or folder with the default app. Folder keywords: downloads, documents, desktop, pictures, music, videos, home."""
    key = path.strip().lower().rstrip("/")
    if key in ("recycle bin", "the recycle bin", "recycling bin", "bin"):
        from ..winapp import desktop_win
        desktop_win.open_shell("shell:RecycleBinFolder")
        return "asked File Explorer to open the Recycle Bin"
    from ..paths import user_path
    p = folder_path(key) if key in FOLDERS else user_path(path)
    if not p.exists():
        from .filesystem import find_named
        p = find_named(path)                     # 'report.pdf': the one file of that name in your folders, or say none/which
    from ..winapp import desktop_win
    return desktop_win.open_path(p)


def open_with(path: str, app: str) -> str:
    p = Path(_expand(path))
    if not p.exists():
        raise FileNotFoundError(f"{p} doesn't exist")
    # An existing path is passed as ONE argument even with spaces (desktop_win.split_args keeps it whole). It used to be wrapped
    # in 'single quotes', which Windows doesn't treat as quoting: "C:\Users\Jo Smith\site" arrived as three broken arguments.
    return open_app(app, str(p))


def running() -> str:
    from ..winapp import control_win as cw
    return cw.running()


# ------------------------------------------------------------------ window layout
def window(action: str, title: str = "") -> str:
    """action: maximize | restore | minimize | fullscreen | left | right | top | bottom | center | close-others. title blank = the active window."""
    from ..winapp import control_win as cw
    return cw.window(action, title)


def workspace(n: int) -> str:
    from ..winapp import control_win as cw
    return cw.workspace(n)


def show_desktop() -> str:
    from ..winapp import control_win as cw
    return cw.show_desktop()


# ------------------------------------------------------------------ system switches
def brightness(action: str, level: int = 50) -> str:
    from ..winapp import control_win as cw
    return cw.brightness(action, level)


def _onoff(v) -> bool:
    s = str(v).strip().lower()
    if s in ("on", "true", "1", "yes", "enable"):
        return True
    if s in ("off", "false", "0", "no", "disable"):
        return False
    raise ValueError("say on or off")


def wifi(state) -> str:
    from ..winapp import control_win as cw
    return cw.wifi(_onoff(state))


def bluetooth(state) -> str:
    from ..winapp import control_win as cw
    return cw.bluetooth(_onoff(state))


def lock() -> str:
    from ..winapp import control_win as cw
    return cw.lock()


def screen_off() -> str:
    from ..winapp import control_win as cw
    return cw.screen_off()


def media(action: str) -> str:
    a = {"play": "play", "resume": "play", "skip": "next", "pause": "pause", "toggle": "play-pause", "playpause": "play-pause", "next": "next", "previous": "previous", "prev": "previous", "stop": "stop"}.get(action.lower())
    if not a:
        raise ValueError("play, pause, toggle, next, previous or stop")
    from ..winapp import desktop_win
    if a in ("play", "pause", "stop"):
        return desktop_win.media_smart(a)
    return desktop_win.media(a)


def power(action: str, minutes: float = 0) -> str:
    from ..winapp import control_win as cw
    return cw.power(action, minutes)


# Windows itself, its security and Pakman: never force-quit by name
NEVER_KILL = {"system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "lsaiso", "svchost", "dwm", "fontdrvhost",
              "sihost", "ctfmon", "explorer", "msmpeng", "nissrv", "securityhealthservice", "securityhealthsystray", "mpdefendercoreservice",
              "spoolsv", "audiodg", "conhost", "taskhostw", "runtimebroker", "startmenuexperiencehost", "searchhost", "shellexperiencehost",
              "python", "pythonw", "pakman", "pacman", "pacman-ai", "powershell", "pwsh", "cmd", "sshd"}


def _image(name: str) -> str:
    n = str(name or "").strip()
    if not re.fullmatch(r"[\w.+-]{2,40}", n) or n.lower().removesuffix(".exe") in NEVER_KILL:
        raise ValueError("refusing: give a plain application process name (Windows' own and security processes are never force-quit)")
    return n if n.lower().endswith(".exe") else n + ".exe"


def matching_processes(name: str, procs=None) -> list[dict]:
    """The exact processes a force-quit of `name` would hit: PID, path and memory, from the Windows process list."""
    img = _image(name).lower()
    if procs is None:                                # cheap: one process-list walk, then a handle only for the matches
        from ..security import monitor_win
        names = monitor_win.process_names()
        if not names:
            procs = monitor_win.snapshot({}, 0)[0]   # (the developer-container stand-in has no Toolhelp walk)
        else:
            k = monitor_win._kernel32()
            procs = []
            for pid, n in names.items():
                if str(n).lower() == img:
                    exe, _t, rss = monitor_win._info(k, pid)
                    procs.append({"pid": pid, "name": n, "exe": exe, "rss": rss})
    return [p for p in procs if str(p.get("name", "")).lower() == img]


def kill_preview(name: str, procs=None) -> str:
    """For the approval card: exactly what will be force-quit."""
    try:
        hits = matching_processes(name, procs)
    except ValueError as e:
        return f"refused: {e}"
    if not hits:
        return f"force-quit {_image(name)} (nothing by that name is running right now)"
    paths = sorted({p.get("exe") or "(path hidden by Windows)" for p in hits})
    return (f"force-quit {len(hits)} process(es) named {_image(name)} - PIDs {', '.join(str(p['pid']) for p in hits[:8])}"
            + ("..." if len(hits) > 8 else "") + f" - {'; '.join(paths[:3])}. Unsaved work in them is lost.")


def kill_app(name: str, procs_after=None) -> str:
    """Force-quit by EXACT process name (taskkill /F /IM), then check the process list. Use app.close first for a polite close."""
    img = _image(name)
    r = _run(["taskkill", "/F", "/IM", img])
    if r.returncode != 0 and "not found" in (r.stdout + r.stderr).lower():
        return f"no running process named '{img}'"
    time.sleep(0.3)
    left = matching_processes(img, procs_after() if procs_after else None)
    if left:
        return (f"Tried to force-quit {img}, but {len(left)} process(es) are still running (PIDs {', '.join(str(p['pid']) for p in left[:8])}) - "
                "Windows may have refused (it could be running as administrator).")
    return f"Force-quit {img} (checked: none left running)." if r.returncode == 0 else f"taskkill couldn't stop {img}: {(r.stderr or r.stdout).strip()[:200]}"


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
    "accessibility": "easeofaccess-display", "text size": "easeofaccess-display", "power": "powersleep", "battery": "batterysaver",
    "night light": "nightlight", "airplane mode": "network-airplanemode", "wallpaper": "personalization-background",
    "background": "personalization-background", "mouse pointer": "easeofaccess-mousepointer", "cursor": "easeofaccess-mousepointer",
    "microphone": "sound", "camera": "privacy-webcam", "default apps": "defaultapps", "lock screen": "lockscreen",
    "themes": "themes", "colors": "colors", "vpn": "network-vpn", "printers": "printers", "focus": "quiethours",
}


def settings(page: str = "system") -> str:
    """Open an allow-listed Windows Settings page."""
    key = re.sub(r"\s+", " ", str(page or "system").strip().lower())
    target = _SETTINGS_PAGES.get(key)
    if target is None:
        raise ValueError("choose a Settings page: system, display, sound, Bluetooth, Wi-Fi, personalization, apps, updates, privacy, storage, notifications, keyboard or mouse")
    os.startfile("ms-settings:" + target)  # noqa: S606 - Windows Settings URI, fixed allow-list only
    return "Opened Windows Settings" + (f" — {key}" if target else "") + "."


def volume(action: str, level: int = 50) -> str:
    """Adjust the default output volume, including set/mute/unmute."""
    a = str(action or "").strip().lower()
    if a not in ("up", "down", "mute", "unmute", "set"):
        raise ValueError("choose up, down, mute, unmute or set")
    level = max(0, min(100, int(level)))
    from ..winapp import control_win
    return control_win.volume(a, level)


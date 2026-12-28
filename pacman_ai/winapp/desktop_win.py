"""Windows desktop control: launch apps, list/focus/close windows, type, press keys, click, clipboard, media keys, volume, screenshots.
Uses only ctypes + PowerShell, so nothing extra has to be installed. Every function raises RuntimeError with a plain message on failure."""
from __future__ import annotations

import ctypes
import difflib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from ..compat import CREATE_NO_WINDOW

APP_ALIASES = {
    "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe",
    "task manager": "taskmgr.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe", "powershell": "powershell.exe", "terminal": "wt.exe", "settings": "ms-settings:",
    "control panel": "control.exe", "snipping tool": "snippingtool.exe", "edge": "msedge.exe", "chrome": "chrome.exe", "firefox": "firefox.exe",
    "word": "winword.exe", "excel": "excel.exe", "powerpoint": "powerpnt.exe", "outlook": "outlook.exe", "spotify": "spotify.exe", "discord": "discord.exe",
    "vscode": "code.cmd", "vs code": "code.cmd", "visual studio code": "code.cmd", "steam": "steam.exe",
}
_START_DIRS = [Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
               Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]


def _need_windows() -> None:
    if os.name != "nt":
        raise RuntimeError("this only works on Windows")


def start_menu_apps() -> dict[str, str]:
    """{lower-case name: path of the .lnk} for everything in the Start Menu."""
    out: dict[str, str] = {}
    for d in _START_DIRS:
        if d.is_dir():
            for p in d.rglob("*.lnk"):
                n = p.stem.lower()
                if "uninstall" not in n and n not in out:
                    out[n] = str(p)
    return out


def resolve_app(name: str, apps: dict[str, str] | None = None) -> tuple[str, str] | None:
    """(kind, target) for an app name, or None. kind: 'lnk' | 'exe' | 'uri'."""
    key = name.strip().lower()
    apps = start_menu_apps() if apps is None else apps
    if key in apps:
        return "lnk", apps[key]
    if key in APP_ALIASES:
        t = APP_ALIASES[key]
        return ("uri" if t.endswith(":") else "exe", t)
    hits = sorted((k for k in apps if key in k), key=len)
    if hits:
        return "lnk", apps[hits[0]]
    close = difflib.get_close_matches(key, list(apps) + list(APP_ALIASES), n=1, cutoff=0.75)
    if close:
        return resolve_app(close[0], apps)
    exe = shutil.which(key.split()[0]) if key else None
    return ("exe", exe) if exe else None


def split_args(args: str) -> list[str]:
    """Arguments for an app: an existing path stays ONE argument even with spaces (C:\\Users\\Jo Smith\\a.txt);
    otherwise Windows-style splitting where "double quotes" group words."""
    a = str(args or "").strip()
    if not a:
        return []
    if os.path.exists(os.path.expandvars(a.strip('"'))):
        return [os.path.expandvars(a.strip('"'))]
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in re.finditer(r'"([^"]*)"|(\S+)', a)]


def open_app(name: str, args: str = "") -> str:
    _need_windows()
    r = resolve_app(name)
    if r is None:
        apps = start_menu_apps()
        close = difflib.get_close_matches(name.lower(), list(apps), n=3, cutoff=0.5)
        if close:                                             # a mission asks which one (core/actions.needs_choice) instead of failing
            from ..core.actions import needs_choice
            raise needs_choice(FileNotFoundError, f"couldn't find an app called '{name}'. Did you mean one of these?", "name", close)
        raise FileNotFoundError(f"couldn't find an app called '{name}'.")
    kind, target = r
    argv = split_args(args)
    if argv and str(target).lower().endswith((".cmd", ".bat")) and any(re.search(r'[&|<>^%!"\r\n]', a) for a in argv):
        # .cmd/.bat launchers (VS Code's code.cmd) run through cmd.exe, which re-parses the arguments: a folder named "R&D" would
        # become a second command. Refuse instead of guessing an escape.
        raise ValueError(f"'{name}' starts through a Windows batch launcher, and that path has a character (& | < > ^ % ! \") "
                         "that cmd.exe would treat as a command. Rename the folder or open it from the app.")
    if kind == "exe" and argv:
        subprocess.Popen([target] + argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif argv and kind == "lnk":                              # a Start Menu shortcut: the file/argument must reach the app too
        os.startfile(target, "open", subprocess.list2cmdline(argv))   # noqa: S606 - ShellExecute with quoted parameters
    elif argv:
        raise ValueError(f"'{name}' opens through a Windows link ({target}), which can't take extra arguments")
    else:
        os.startfile(target)                                  # noqa: S606 - the shell's own "open": handles .lnk, .exe, ms-settings:
    return f"launched {name}" + (f" with {len(argv)} argument(s)" if argv else "")


def list_apps(query: str = "") -> str:
    names = sorted(set(start_menu_apps()) | set(APP_ALIASES))
    if query:
        names = [n for n in names if query.lower() in n]
    return "\n".join(names[:80]) or "no matching applications"


def open_shell(target: str) -> None:
    """A Windows shell folder by its shell: name (e.g. shell:RecycleBinFolder) in File Explorer."""
    _need_windows()
    subprocess.Popen(["explorer.exe", target], creationflags=CREATE_NO_WINDOW)


def open_path(path: Path) -> str:
    _need_windows()
    os.startfile(str(path))                                   # noqa: S606
    return f"opened {path}"


# ------------------------------------------------------------------------------------------------- windows
def _windows() -> list[tuple[int, str]]:
    _need_windows()
    u = ctypes.windll.user32
    found: list[tuple[int, str]] = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _l):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value and buf.value != "Program Manager":
                    found.append((hwnd, buf.value))
        return True
    u.EnumWindows(proto(cb), 0)
    return found


def _proc_name(hwnd) -> str:
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k.OpenProcess(0x1000, False, pid.value)                 # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = ctypes.c_ulong(520)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        k.CloseHandle(h)


def spotify_title() -> str | None:
    """The Spotify app's window title (None = Spotify isn't running). Spotify shows 'Artist - Song' while playing and
    'Spotify' / 'Spotify Premium' / 'Spotify Free' while paused - the only reliable play state Windows gives us without an API."""
    _need_windows()
    u = ctypes.windll.user32
    titles: list[str] = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _l):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value and _proc_name(hwnd) == "spotify.exe":
                titles.append(buf.value)
        return True
    u.EnumWindows(proto(cb), 0)
    real = [t for t in titles if t not in ("GDI+ Window", "MSCTFIME UI", "Default IME") and not t.startswith(("GDI+", "Chrome Legacy"))]
    return real[0] if real else None


def spotify_state(title: str | None) -> str:
    if title is None:
        return "off"
    return "paused" if title.strip().lower() in ("spotify", "spotify premium", "spotify free") else "playing"


def media_smart(action: str, title_fn=None, tap=None) -> str:
    """Play/pause that knows what Spotify is doing, so 'stop the music' never STARTS music (the media key is a toggle)."""
    title_fn = title_fn or spotify_title
    tap = tap or (lambda code: _tap([code]))
    t = title_fn()
    st = spotify_state(t)
    if action in ("pause", "stop"):
        if st == "playing":
            tap(MEDIA["play-pause"])
            return "Paused Spotify."
        if st == "paused":
            return "Spotify is already paused."
        tap(MEDIA["stop"])                                       # another player: the Stop key never starts anything
        return "Sent the stop key to whatever is playing."
    if action == "play":
        if st == "playing":
            return f"Already playing: {t}"
        tap(MEDIA["play-pause"])
        return "Playing." if st == "paused" else "Sent play."
    return media(action)


def list_windows() -> str:
    return "\n".join(t for _h, t in _windows()) or "no windows"


def _find(title: str) -> int:
    t = title.lower()
    for h, name in _windows():
        if t in name.lower():
            return h
    raise RuntimeError(f"no window matching '{title}'")


def foreground() -> int:
    f = ctypes.windll.user32.GetForegroundWindow
    f.restype = ctypes.c_void_p                               # a handle, not a C int (no sign flip on high values)
    return int(f() or 0)


def focus(title: str, wait: float = 2.0) -> str:
    """Bring the window to the front and CHECK it is the active window (Windows may refuse; then say so)."""
    return focus_hwnd(_find(title), title, wait)


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("hwndActive", ctypes.c_void_p), ("hwndFocus", ctypes.c_void_p),
                ("hwndCapture", ctypes.c_void_p), ("hwndMenuOwner", ctypes.c_void_p), ("hwndMoveSize", ctypes.c_void_p),
                ("hwndCaret", ctypes.c_void_p), ("rcCaret", ctypes.c_long * 4)]


def in_menu_mode(h: int) -> bool:
    """Is the window's UI thread in a menu loop (menu bar activated by Alt, an open menu, the system menu)? Keystrokes sent
    now would go to the menu, not the document."""
    u = ctypes.windll.user32
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    tid = u.GetWindowThreadProcessId(ctypes.c_void_p(h), None)
    info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if not tid or not u.GetGUIThreadInfo(tid, ctypes.byref(info)):
        return False
    return bool(info.flags & (0x4 | 0x8 | 0x10))              # GUI_INMENUMODE | GUI_SYSTEMMENUMODE | GUI_POPUPMENUMODE


def _leave_menu_mode(h: int) -> None:
    """End a menu loop with Escape - only while Windows reports one (Escape is never sent to a normal window or a dialog)."""
    u = ctypes.windll.user32
    for _ in range(3):
        if not in_menu_mode(h):
            return
        u.keybd_event(0x1B, 0, 0, 0)
        u.keybd_event(0x1B, 0, 2, 0)
        time.sleep(0.08)


def focus_hwnd(h: int, title: str = "", wait: float = 2.0) -> str:
    """focus() for an exact window handle (no title matching)."""
    _need_windows()
    title = title or str(h)
    u = ctypes.windll.user32
    if u.IsIconic(h):
        u.ShowWindow(h, 9)                                    # SW_RESTORE only when minimised (keeps a maximised window maximised)
    if foreground() == int(h):                                # already in front: no Alt tap (it would open the window's menu bar
        _leave_menu_mode(h)                                   # and swallow the next shortcut, e.g. Ctrl+S); but if a menu loop
        return f"focused '{title}' (checked: it is the active window)"   # is still active (Alt or a closed menu), end it
    deadline = time.time() + wait
    while True:
        u.keybd_event(0x12, 0, 0, 0)                          # a tap of Alt lets us take the foreground
        u.keybd_event(0x12, 0, 2, 0)
        u.SetForegroundWindow(h)
        if foreground() == int(h):
            # Windows can report the new foreground HWND before its input queue has
            # finished leaving a menu/dialog transition. Require it to remain active
            # briefly so the next SendInput call doesn't lose its first keystroke.
            time.sleep(0.08)
            if foreground() == int(h):
                _leave_menu_mode(h)
                return f"focused '{title}' (checked: it is the active window)"
        if time.time() > deadline:
            raise RuntimeError(f"Windows didn't let me bring '{title}' to the front (another window kept focus). Click it once and ask again.")
        time.sleep(0.1)


def close(title: str) -> str:
    ctypes.windll.user32.PostMessageW(_find(title), 0x0010, 0, 0)       # WM_CLOSE: asks politely, the app may ask to save first
    return f"asked '{title}' to close"


# ------------------------------------------------------------------------------------------------- keyboard / mouse
VK = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "super": 0x5B, "win": 0x5B, "windows": 0x5B, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
      "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D, "printscreen": 0x2C,
      "plus": 0xBB, "minus": 0xBD}                       # VK_OEM_PLUS / VK_OEM_MINUS: Ctrl+plus/minus zoom in browsers and most apps
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
MEDIA = {"play-pause": 0xB3, "play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
VOLUME = {"up": 0xAF, "down": 0xAE, "mute": 0xAD, "unmute": 0xAD}


def parse_combo(combo: str) -> list[int]:
    codes = []
    for part in re.split(r"[+\s]+", combo.strip().lower()):
        if not part:
            continue
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and part.isalnum():
            codes.append(ord(part.upper()))
        else:
            raise ValueError(f"unknown key '{part}'")
    if not codes:
        raise ValueError("no keys given")
    return codes


def _tap(codes: list[int]) -> None:
    u = ctypes.windll.user32
    for c in codes:
        u.keybd_event(c, 0, 0, 0)
    for c in reversed(codes):
        u.keybd_event(c, 0, 2, 0)


def press_key(combo: str) -> str:
    _need_windows()
    codes = parse_combo(combo)
    guard_input(foreground(), "press keys")
    _tap(codes)
    return f"pressed {combo}"


class _KI(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]


class _IN(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KI), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "iexplore.exe", "arc.exe"}


def foreground_is_browser() -> tuple[bool, str]:
    """(is a web browser, process name) for the active window: secrets are only ever typed into a browser."""
    h = foreground()
    name = _proc_name(h) if h else ""
    return name in BROWSERS, name or "nothing"


SHOULD_STOP = lambda: False                                   # noqa: E731 - the app points this at Guardian's Emergency Stop
INPUT_POLICY = lambda hwnd: ""                                # noqa: E731 - the app points this at winapp/apppolicy.py (per-app permissions)


def window_pid(hwnd) -> int:
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
    return int(pid.value)


def window_at(x: int, y: int) -> int:
    """The top-level window under a screen point (what a click there lands in)."""
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.WindowFromPoint.restype = ctypes.c_void_p
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.GetAncestor.restype = ctypes.c_void_p
    u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    h = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    return int(u.GetAncestor(h, 2) or h or 0)                  # GA_ROOT


def window_exists(hwnd) -> bool:
    try:
        return bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(int(hwnd))))
    except AttributeError:
        return True                               # not Windows (unit tests with a fake identity): decide on what we were given


def guard_input(hwnd, what: str) -> None:
    """Per-app permissions (blueprint 124): refuse input into a window the policy doesn't allow. Raises PermissionError."""
    if not hwnd or not window_exists(hwnd):
        return                                    # a closed window: no input can land; the action itself reports NO_WINDOW
    why = INPUT_POLICY(int(hwnd))
    if why:
        raise PermissionError(f"Pakman won't {what} {why}")
USER_TOOK_OVER = lambda: ""                                   # noqa: E731 - the app points this at the hands-off guard (winapp/takeover.py)


def utf16_units(text: str) -> list[int]:
    """UTF-16 code units: emoji and other characters above U+FFFF become a surrogate pair (KEYEVENTF_UNICODE needs that)."""
    data = text.encode("utf-16-le")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def type_text(text: str, delay_ms: int = 15) -> str:
    """Type into the active window. Windows reports how many key events it accepted; 0 means it was blocked
    (for example the window runs as administrator and Pakman doesn't), and that is reported, not hidden."""
    _need_windows()
    u = ctypes.windll.user32
    target = foreground()
    guard_input(target, "type")
    sent = 0
    for unit in utf16_units(text.replace("\r\n", "\n").replace("\n", "\r")):   # Enter is \r for edit controls
        if SHOULD_STOP():
            raise RuntimeError(f"Emergency Stop: typing stopped after {sent} of {len(text)} characters")
        if USER_TOOK_OVER():
            raise RuntimeError(f"stopped typing after {sent} of {len(text)} characters: {USER_TOOK_OVER()}, so you have control")
        for flags in (0x0004, 0x0004 | 0x0002):               # KEYEVENTF_UNICODE down, then up
            i = _IN(type=1)
            i.ki = _KI(0, unit, flags, 0, None)
            if u.SendInput(1, ctypes.byref(i), ctypes.sizeof(_IN)) != 1:
                raise RuntimeError(f"Windows blocked the typing after {sent} of {len(text)} characters (the window may be running as administrator)")
        sent += 1
        if delay_ms:
            time.sleep(delay_ms / 1000)
        if foreground() != target:
            raise RuntimeError(f"stopped typing after {sent} characters: a different window came to the front")
    return f"typed {len(text)} characters into the active window"


def click(x: int, y: int, button: int = 1) -> str:
    _need_windows()
    guard_input(window_at(x, y), "click")
    u = ctypes.windll.user32
    u.SetCursorPos(int(x), int(y))
    down, up = {1: (0x2, 0x4), 2: (0x20, 0x40), 3: (0x8, 0x10)}.get(int(button), (0x2, 0x4))
    u.mouse_event(down, 0, 0, 0, 0)
    u.mouse_event(up, 0, 0, 0, 0)
    return f"clicked ({x}, {y})"


def media(action: str) -> str:
    _need_windows()
    code = MEDIA.get(action)
    if code is None:
        raise ValueError("play, pause, toggle, next, previous or stop")
    _tap([code])
    return f"media: {action}"


def volume(action: str, level: int = 50) -> str:
    _need_windows()
    u = ctypes.windll.user32
    if action in ("up", "down"):
        for _ in range(3):                                    # each key press is 2%: about 6%
            _tap([VOLUME[action]])
    elif action in ("mute", "unmute"):                          # the key TOGGLES: pressing it for "unmute" on an unmuted PC mutes it
        raise RuntimeError("the mute key is a toggle and the current mute state is unknown; use control_win.volume")
    elif action == "set":
        for _ in range(50):
            _tap([VOLUME["down"]])
        for _ in range(max(0, min(100, int(level))) // 2):
            _tap([VOLUME["up"]])
    else:
        raise ValueError("action must be up, down, mute, unmute or set")
    del u
    return f"volume {action}" + (f" {level}%" if action == "set" else "")


# ------------------------------------------------------------------------------------------------- clipboard / screenshot
def _ps(script: str, stdin: str | None = None, timeout: float = 20) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], input=stdin, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout, creationflags=CREATE_NO_WINDOW)


def clipboard_get(max_chars: int = 8000) -> str:
    r = _ps("[Console]::OutputEncoding=[Text.Encoding]::UTF8;Get-Clipboard -Raw")
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or "clipboard is empty")
    out = r.stdout
    if out.endswith("\r\n"):                                 # PowerShell adds a line break after the value
        out = out[:-2]
    elif out.endswith("\n"):
        out = out[:-1]
    return out[:max_chars]


def clipboard_set(text: str) -> str:
    r = _ps("[Console]::InputEncoding=[Text.Encoding]::UTF8;$t=[Console]::In.ReadToEnd();Set-Clipboard -Value $t", stdin=text)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:120] or "couldn't set the clipboard")
    norm = lambda s: s.replace("\r\n", "\n").rstrip("\n")       # noqa: E731
    try:
        back = clipboard_get(max(len(text) + 16, 8000))
    except RuntimeError:
        back = None
    if back is None or norm(back) != norm(text):
        raise RuntimeError("Windows didn't keep the text on the clipboard (another app may be holding it) - try again")
    return f"copied {len(text)} characters to the clipboard (checked)"


PRIVATE_CLIP = (
    # a secret on the clipboard: keep it OUT of Windows clipboard history (Win+V) and cloud clipboard sync, and tell
    # clipboard monitors to ignore it (the formats Windows documents for password managers)
    "[Console]::InputEncoding=[Text.Encoding]::UTF8;$t=[Console]::In.ReadToEnd();"
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$d=New-Object System.Windows.Forms.DataObject;"
    "$d.SetData([System.Windows.Forms.DataFormats]::UnicodeText,$t);"
    "foreach($f in 'CanIncludeInClipboardHistory','CanUploadToCloudClipboard'){"
    "$d.SetData($f,(New-Object System.IO.MemoryStream(,[byte[]](0,0,0,0))))};"
    "$d.SetData('ExcludeClipboardContentFromMonitorProcessing',(New-Object System.IO.MemoryStream(,[byte[]](1,0,0,0))));"
    "[System.Windows.Forms.Clipboard]::SetDataObject($d,$true,5,100);"
    "$o=@{formats=@([System.Windows.Forms.Clipboard]::GetDataObject().GetFormats())};$o | ConvertTo-Json -Compress -Depth 5"
)


def clipboard_set_private(text: str) -> dict:
    """Put a secret on the clipboard excluded from clipboard history and cloud sync; checks the text and the exclusion
    formats are there. Returns {'formats': [...]} - never the text."""
    r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-Command", PRIVATE_CLIP],
                       input=text, capture_output=True, text=True, encoding="utf-8", timeout=20, creationflags=CREATE_NO_WINDOW)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[:160] or "couldn't set the clipboard")
    import json as _json
    try:
        fm = _json.loads(r.stdout.strip().splitlines()[-1]).get("formats") or []
    except (ValueError, IndexError):
        fm = []
    if "CanIncludeInClipboardHistory" not in fm:
        raise RuntimeError("Windows didn't accept the 'keep out of clipboard history' marker, so I cleared it again")
    try:
        back = clipboard_get(len(text) + 16)
    except RuntimeError:
        back = None
    if back is None or back.replace("\r\n", "\n").rstrip("\n") != text.replace("\r\n", "\n").rstrip("\n"):
        raise RuntimeError("Windows didn't keep the text on the clipboard (another app may be holding it) - try again")
    return {"formats": fm}


def clipboard_clear() -> None:
    subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms;[System.Windows.Forms.Clipboard]::Clear()"],
                   capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW)


SHOT_SCRIPT = (
    # DPI-aware first: otherwise Windows hands a scaled-down virtual screen to PowerShell and at 125-150 % only part is captured
    "Add-Type -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();' -Name D -Namespace PMShot;"
    "[PMShot.D]::SetProcessDPIAware() | Out-Null;"
    "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
    "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;$g=[System.Drawing.Graphics]::FromImage($bmp);"
    "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
    "$bmp.Save($env:PAKMAN_SHOT,[System.Drawing.Imaging.ImageFormat]::Png);$g.Dispose();$bmp.Dispose();"
    "Write-Output ('{0}x{1}' -f $b.Width,$b.Height)")


def screenshot(out: str) -> str:
    """The whole virtual desktop (all monitors) as PNG. The path travels in an environment variable: after -Command,
    PowerShell joins extra arguments into the command text, so 'C:\\Users\\Jo Smith\\...' was split (and could be code)."""
    import base64
    env = dict(os.environ, PAKMAN_SHOT=str(out))
    enc = base64.b64encode(SHOT_SCRIPT.encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], capture_output=True, text=True,
                       timeout=30, env=env, creationflags=CREATE_NO_WINDOW)
    p = Path(out)
    try:
        ok = p.stat().st_size > 64 and p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    except OSError:
        ok = False
    if r.returncode or not ok:
        raise RuntimeError(r.stderr.strip()[:160] or "screenshot failed (no PNG was written)")
    try:                                   # what must be blacked out if this picture ever goes to a cloud model (blueprint 88)
        from ..computer import screenshare
        screenshare.note_capture(out)
    except Exception:  # noqa: BLE001 - note_capture records its own errors; a failure here only means no cloud sharing
        pass
    return out


# ------------------------------------------------------------------------------------------------- any app's media (SMTC)
SMTC_SCRIPT = r'''
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
foreach ($s in $mgr.GetSessions()) {
  $p = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
  $i = $s.GetPlaybackInfo()
  "PMS`t" + $s.SourceAppUserModelId + "`t" + $i.PlaybackStatus + "`t" + $p.Artist + "`t" + $p.Title
}
'''


def parse_sessions(out: str) -> list[dict]:
    """Lines 'PMS<TAB>app<TAB>status<TAB>artist<TAB>title' -> dicts (playing ones first)."""
    rows = []
    for line in (out or "").splitlines():
        parts = line.rstrip("\r").split("\t")
        if len(parts) >= 5 and parts[0] == "PMS":
            app_id = parts[1]
            name = re.sub(r"(?i)\.exe$", "", re.split(r"[!\\/]", app_id)[-1]).replace("_", " ")
            name = {"msedge": "Edge", "chrome": "Chrome", "firefox": "Firefox", "spotify": "Spotify", "vlc": "VLC"}.get(name.lower(), name)
            if "spotify" in app_id.lower():
                name = "Spotify"
            rows.append({"app": name, "status": parts[2].strip().lower(), "artist": parts[3].strip(), "title": parts[4].strip()})
    return sorted(rows, key=lambda r: r["status"] != "playing")


def media_sessions(run=subprocess.run) -> list[dict]:
    """What every app that plays media reports to Windows (the same thing the volume pop-up shows). Empty if none / unsupported."""
    try:
        r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", SMTC_SCRIPT],
                capture_output=True, text=True, timeout=12, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
        return parse_sessions(r.stdout)
    except (OSError, subprocess.SubprocessError):
        return []


def now_playing_text(sessions: list[dict], spotify: str | None = None) -> str:
    playing = [s for s in sessions if s["status"] == "playing" and (s["title"] or s["artist"])]
    if playing:
        s = playing[0]
        what = f"{s['artist']} - {s['title']}" if s["artist"] and s["title"] else (s["title"] or s["artist"])
        return f"{what} on {s['app']}."
    if spotify and spotify_state(spotify) == "playing":
        return f"{spotify} on Spotify."
    paused = [s for s in sessions if s["title"]]
    if paused:
        s = paused[0]
        return f"Nothing is playing right now. {s['app']} is paused on {s['title']}."
    return "Nothing is playing right now."

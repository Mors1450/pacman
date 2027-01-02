"""Filesystem locations. Everything Pakman stores lives under %APPDATA%\\PacMan (or $PACMAN_HOME)."""
from __future__ import annotations

import os
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PKG_DIR.parent


def default_home() -> Path:
    return Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / "PacMan"   # legacy name: existing data survives upgrades


def home() -> Path:
    h = Path(os.environ.get("PACMAN_HOME") or default_home())
    h.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(h, 0o700)
    except OSError:
        pass
    return h


def frozen() -> bool:
    import sys
    return bool(getattr(sys, "frozen", False))


def source_root() -> Path:
    """Folder holding the editable .py source of Pakman's package (the packaged app ships a copy next to the exe)."""
    if frozen():
        import sys
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "src" / "pacman_ai"
    return PKG_DIR


def overlay_root() -> Path:
    """Where improved modules are written in the packaged app (see overlay.py)."""
    return home() / "overlay"


def sub(*parts: str) -> Path:
    p = home().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def file(name: str) -> Path:
    return home() / name


# Windows known folders. OneDrive "folder backup" (on by default on many Windows 10/11 PCs) moves Desktop/Documents/Pictures to
# %USERPROFILE%\OneDrive\..., and users can move any of them; %USERPROFILE%\Desktop may then be an empty leftover. So "~/Desktop"
# must mean the folder Windows actually shows as the Desktop (SHGetKnownFolderPath), not a guess.
KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B", "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43", "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_KNOWN_CACHE: dict[str, str] = {}


def known_folder(name: str) -> Path:
    """The real Desktop/Documents/Downloads/Pictures/Music/Videos folder; ~/<Name> when Windows can't say (or off Windows)."""
    key = str(name or "").strip().lower()
    if key not in KNOWN_FOLDERS:
        raise KeyError(name)
    if key in _KNOWN_CACHE:
        return Path(_KNOWN_CACHE[key])
    found = ""
    if os.name == "nt":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
            u = uuid.UUID(KNOWN_FOLDERS[key])
            fid = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                found = out.value or ""
                ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:  # noqa: BLE001 - fall back to the default location
            found = ""
    if found:                                        # only Windows' own answer is cached; the fallback follows the current home
        _KNOWN_CACHE[key] = found
        return Path(found)
    return Path.home() / key.capitalize()


def user_path(path: str) -> Path:
    """expanduser, but '~/Desktop/...' (and the other known folders) go to where Windows really keeps them."""
    s = str(path)
    import re as _re
    m = _re.match(r"^~[\\/]+([A-Za-z]+)(?:[\\/]+(.*))?$", s)
    if m and m.group(1).lower() in KNOWN_FOLDERS:
        base = known_folder(m.group(1))
        return base / m.group(2) if m.group(2) else base
    plain = Path(os.path.expanduser(s))
    mapped = _known_folder_guess(s)
    if mapped is not None and not plain.exists():
        return mapped
    return plain


def expand(path) -> str:
    """expanduser for everything that reads or writes YOUR files: the same mapping as the file tools (user_path), so
    '~/Documents/x' means the Documents Windows shows (OneDrive included) everywhere, not just in fs.*. Empty stays empty."""
    s = "" if path is None else str(path)
    if not s.strip():
        return s
    try:
        return str(user_path(s))
    except Exception:  # noqa: BLE001 - a path Windows can't form: the plain reading
        return os.path.expanduser(s)


def _known_folder_guess(s: str) -> Path | None:
    """How AI models (and people) write 'my Documents' when they don't know the real path - measured with qwen2.5 on CI:
    'Documents/notes.txt', 'D:\\Documents\\notes.txt', 'C:\\Users\\User\\Documents\\notes.txt'. Each means YOUR Documents folder.
    Used only when the path as written doesn't exist; a real folder of that name always wins. None when it isn't one of these."""
    import re as _re
    parts = [p for p in _re.split(r"[\\/]+", s.strip()) if p]
    if not parts:
        return None
    if _re.fullmatch(r"[A-Za-z]:", parts[0]):                      # X:\Documents\... or X:\Users\<someone>\Documents\...
        rest = parts[1:]
        if len(rest) >= 2 and rest[0].lower() == "users" and rest[2:3] and rest[2].lower() in KNOWN_FOLDERS:
            if Path(parts[0] + "\\", "Users", rest[1]).exists():
                return None                                      # a real other profile: never redirected
            rest = rest[2:]
        if not rest or rest[0].lower() not in KNOWN_FOLDERS:
            return None
        return known_folder(rest[0]).joinpath(*rest[1:])
    if s.strip().startswith(("/", "\\", "~", ".")):
        return None
    if parts[0].lower() in KNOWN_FOLDERS:                          # relative 'Documents/notes.txt'
        return known_folder(parts[0]).joinpath(*parts[1:])
    return None

"""Start Pakman when you sign in to Windows.

One switch, shared with Settings > "Start with Windows" and the installer's "Start Pakman when I sign in" option: the per-user
HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run value. No administrator rights, no service, nothing system-wide.
`winreg` can be passed in so tests can use a fake registry."""
from __future__ import annotations

from ..winapp import platform as P


def status(winreg=None) -> dict:
    on = P.autostart_enabled(winreg)
    return {"starts_with_windows": "yes" if on else "no", "command": P.autostart_command() if on else ""}


def install(winreg=None) -> list[str]:
    if not P.set_autostart(True, winreg) or not P.autostart_enabled(winreg):          # verify it reads back, not just "no error"
        return ["couldn't write the Windows startup entry (HKCU Run)"]
    return ["Pakman will start when you sign in to Windows (Settings > Start with Windows shows the same switch)"]


def uninstall(winreg=None) -> list[str]:
    was = P.autostart_enabled(winreg)
    if not P.set_autostart(False, winreg) or P.autostart_enabled(winreg):
        return ["couldn't remove the Windows startup entry"]
    return ["Pakman won't start by itself any more" if was else "Pakman wasn't set to start with Windows"]

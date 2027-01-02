"""Windows privacy switches for the microphone and camera (blueprint 62), read from the same registry values the Settings app
writes: HKLM/HKCU ...\\CapabilityAccessManager\\ConsentStore\\<microphone|webcam> "Value" = Allow | Deny, and the
"NonPackaged" subkey for desktop apps such as Pakman. Read-only: Pakman never flips these; it tells you the exact switch.
A missing value means not set (Windows treats it as Allow)."""
from __future__ import annotations

BASE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
WORDS = {"microphone": ("Microphone", "microphone", "ms-settings:privacy-microphone"),
         "webcam": ("Camera", "camera", "ms-settings:privacy-webcam")}


def _value(reg, hive, path: str, name: str):
    try:
        with reg.OpenKey(hive, path) as k:
            return reg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def read(capability: str, reg=None) -> dict:
    """{'pc', 'user', 'desktop_apps', 'blocked', 'why', 'settings'} for 'microphone' or 'webcam'."""
    if capability not in WORDS:
        raise ValueError("unknown capability")
    if reg is None:
        import winreg as reg
    page, noun, uri = WORDS[capability]
    key = BASE + "\\" + capability
    pc = _value(reg, reg.HKEY_LOCAL_MACHINE, key, "Value")
    user = _value(reg, reg.HKEY_CURRENT_USER, key, "Value")
    desk = _value(reg, reg.HKEY_CURRENT_USER, key + r"\NonPackaged", "Value")
    why = ""
    if str(pc).lower() == "deny":
        why = (f"{page} access is OFF for this whole PC (Settings > Privacy & security > {page} > '{page} access'; "
               "changing it needs an administrator).")
    elif str(user).lower() == "deny":
        why = f"'Let apps access your {noun}' is OFF (Settings > Privacy & security > {page})."
    elif str(desk).lower() == "deny":
        why = (f"'Let desktop apps access your {noun}' is OFF, and Pakman is a desktop app "
               f"(Settings > Privacy & security > {page}, at the bottom).")
    return {"pc": pc, "user": user, "desktop_apps": desk, "blocked": bool(why), "why": why, "settings": uri}


def mic_block(reg=None) -> str:
    """The exact reason Windows blocks Pakman's microphone, or '' (not blocked, or this isn't Windows)."""
    try:
        return read("microphone", reg)["why"]
    except Exception:  # noqa: BLE001 - no winreg off Windows, or the key can't be read: can't tell
        return ""

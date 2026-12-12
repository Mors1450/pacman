"""Cameras: which cameras Windows knows about, whether Windows privacy settings block camera access, and which apps are using
the camera right now. Read-only: nothing here opens, previews or turns on a camera.

  Devices        Get-PnpDevice -Class Camera,Image (present devices; disabled ones are reported as disabled)
  Privacy        HKLM/HKCU ...\\CapabilityAccessManager\\ConsentStore\\webcam  "Value" = Allow | Deny
                   HKLM  = 'Camera access' for the whole PC (Settings > Privacy & security > Camera, needs admin to change)
                   HKCU  = 'Let apps access your camera' for you
                   HKCU\\NonPackaged = 'Let desktop apps access your camera' (Pakman is a desktop app, so THIS one decides for Pakman)
  In use now     each app's subkey has LastUsedTimeStart/LastUsedTimeStop; Stop == 0 while the app holds the camera.

Pakman never changes these settings; it tells you which switch to flip. Taking a photo stays a separate tool that always asks."""
from __future__ import annotations

import os

from . import winps

CONSENT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
SETTINGS_URI = "ms-settings:privacy-webcam"

DEVICES = r"""
$rows = @(Get-PnpDevice -Class Camera,Image -ErrorAction SilentlyContinue | Where-Object { $_.Present } | ForEach-Object {
  [pscustomobject]@{ name = [string]$_.FriendlyName; status = [string]$_.Status; class = [string]$_.Class; instance = [string]$_.InstanceId }
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""


def _value(reg, hive, path: str, name: str):
    try:
        with reg.OpenKey(hive, path) as k:
            return reg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def privacy(reg=None) -> dict:
    """{'pc': Allow|Deny|None, 'user': ..., 'desktop_apps': ..., 'blocked': bool, 'why': str}. None = not set (Windows treats it as Allow)."""
    if reg is None:
        import winreg as reg
    pc = _value(reg, reg.HKEY_LOCAL_MACHINE, CONSENT, "Value")
    user = _value(reg, reg.HKEY_CURRENT_USER, CONSENT, "Value")
    desk = _value(reg, reg.HKEY_CURRENT_USER, CONSENT + r"\NonPackaged", "Value")
    why = ""
    if str(pc).lower() == "deny":
        why = "Camera access is OFF for this whole PC (Settings > Privacy & security > Camera > 'Camera access'; changing it needs an administrator)."
    elif str(user).lower() == "deny":
        why = "'Let apps access your camera' is OFF (Settings > Privacy & security > Camera)."
    elif str(desk).lower() == "deny":
        why = "'Let desktop apps access your camera' is OFF, and Pakman is a desktop app (Settings > Privacy & security > Camera, at the bottom)."
    return {"pc": pc, "user": user, "desktop_apps": desk, "blocked": bool(why), "why": why}


def in_use(reg=None) -> list[str]:
    """Apps holding the camera right now (from Windows' own usage records)."""
    if reg is None:
        import winreg as reg
    users = []
    for sub, packaged in ((CONSENT, True), (CONSENT + r"\NonPackaged", False)):
        try:
            k = reg.OpenKey(reg.HKEY_CURRENT_USER, sub)
        except OSError:
            continue
        with k:
            i = 0
            while True:
                try:
                    name = reg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if packaged and name == "NonPackaged":
                    continue
                stop = _value(reg, reg.HKEY_CURRENT_USER, sub + "\\" + name, "LastUsedTimeStop")
                start = _value(reg, reg.HKEY_CURRENT_USER, sub + "\\" + name, "LastUsedTimeStart")
                if start and stop == 0:
                    users.append(name.replace("#", "\\").rsplit("\\", 1)[-1] if not packaged else name.split("_")[0])
    return users


def devices(run=None) -> list[dict]:
    run = run or winps.run_json
    return winps.as_list(run(DEVICES, {}, timeout=30))


def report(run=None, reg=None) -> str:
    if run is None and reg is None:
        winps.need_windows()
    cams = devices(run)
    pv = privacy(reg)
    using = in_use(reg)
    lines = []
    if not cams:
        lines.append("Windows lists no cameras on this PC.")
    else:
        lines.append(f"{len(cams)} camera(s):")
        for c in cams:
            st = {"OK": "ready", "Error": "has a driver problem", "Degraded": "degraded", "Unknown": "disabled or unplugged"}.get(c.get("status"), c.get("status") or "?")
            lines.append(f"  {c['name']} - {st}")
    lines.append(("Camera access is BLOCKED for Pakman: " + pv["why"]) if pv["blocked"] else
                 "Windows privacy settings allow desktop apps like Pakman to use the camera (it still asks you before every photo).")
    lines.append("In use right now by: " + ", ".join(using) if using else "No app is using the camera right now.")
    return "\n".join(lines)


def status(reg=None) -> dict:
    """For the Capability Center: privacy state + live use, no PowerShell (fast)."""
    if reg is None and os.name != "nt":
        return {"supported": False}
    return {"supported": True, "privacy": privacy(reg), "in_use": in_use(reg), "settings": SETTINGS_URI}

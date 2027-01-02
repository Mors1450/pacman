"""Startup apps (blueprint 392): what starts when you sign in to Windows, and turning an item off or on - the same switch as
Task Manager > Startup apps (the Explorer\\StartupApproved registry values). Nothing is deleted: turning an item off only marks it
disabled, so it can be turned back on at any time, by Pakman, Task Manager or Settings > Apps > Startup.

Your own (per-user) items can be changed without administrator rights. Machine-wide items are listed but marked as needing
administrator; Pakman doesn't change them (use Task Manager, which asks Windows for permission itself).
`reg` is the winreg module; tests pass a labelled fake. Each change is read back before it is reported."""
from __future__ import annotations

import os
import struct
import time

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def approved_state(value: bytes | None) -> bool:
    """StartupApproved data -> enabled? Missing = enabled; first byte 2 or 6 = enabled, odd values (3, 7) = disabled."""
    if not value:
        return True
    return value[0] % 2 == 0


def approved_bytes(enabled: bool, now: float | None = None) -> bytes:
    """What Task Manager writes: 02 + zeros when enabled; 03 + the FILETIME it was disabled."""
    if enabled:
        return bytes([2]) + bytes(11)
    ft = int(((now or time.time()) + 11644473600) * 10_000_000)
    return bytes([3, 0, 0, 0]) + struct.pack("<Q", ft)


def _values(reg, hive, path) -> list[tuple[str, object]]:
    out = []
    try:
        with reg.OpenKey(hive, path) as k:
            i = 0
            while True:
                try:
                    name, data, _t = reg.EnumValue(k, i)
                except OSError:
                    break
                out.append((name, data))
                i += 1
    except OSError:
        pass
    return out


def _read_approved(reg, hive, sub: str, name: str) -> bytes | None:
    try:
        with reg.OpenKey(hive, APPROVED + "\\" + sub) as k:
            data, _t = reg.QueryValueEx(k, name)
            return bytes(data) if data is not None else None
    except OSError:
        return None


def _startup_folder(common: bool) -> str:
    base = os.environ.get("ProgramData" if common else "APPDATA", "")
    return os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs", "StartUp") if base else ""


def items(reg=None) -> list[dict]:
    if reg is None:
        import winreg as reg
    out = []
    for hive, path, sub, scope in ((reg.HKEY_CURRENT_USER, RUN, "Run", "you"), (reg.HKEY_LOCAL_MACHINE, RUN, "Run", "all users"),
                                   (reg.HKEY_LOCAL_MACHINE, RUN32, "Run32", "all users")):
        for name, cmd in _values(reg, hive, path):
            out.append({"id": f"{'user' if scope == 'you' else 'machine'}:{sub}:{name}", "name": name, "command": str(cmd)[:300],
                        "where": f"registry ({scope})", "enabled": approved_state(_read_approved(reg, hive, sub, name)),
                        "changeable": scope == "you"})
    for common in (False, True):
        folder = _startup_folder(common)
        if folder and os.path.isdir(folder):
            hive = reg.HKEY_LOCAL_MACHINE if common else reg.HKEY_CURRENT_USER
            for f in sorted(os.listdir(folder)):
                if f.lower() == "desktop.ini":
                    continue
                out.append({"id": f"{'machine' if common else 'user'}:StartupFolder:{f}", "name": os.path.splitext(f)[0], "command": os.path.join(folder, f),
                            "where": "Startup folder (" + ("all users" if common else "you") + ")",
                            "enabled": approved_state(_read_approved(reg, hive, "StartupFolder", f)), "changeable": not common})
    return out


def find(query: str, reg=None) -> list[dict]:
    q = str(query or "").strip().lower()
    all_ = items(reg)
    exact = [i for i in all_ if i["id"].lower() == q or i["name"].lower() == q]
    return exact or [i for i in all_ if q and q in i["name"].lower()]


def set_enabled(query: str, enabled: bool, reg=None) -> str:
    if reg is None:
        import winreg as reg
    hits = find(query, reg)
    if not hits:
        raise ValueError(f"nothing called '{query}' starts with Windows. Say 'show my startup apps' to see the list.")
    if len(hits) > 1:
        raise ValueError(f"'{query}' matches {len(hits)} startup items: " + "; ".join(h["name"] for h in hits[:6]) + ". Say which one.")
    it = hits[0]
    if not it["changeable"]:
        raise PermissionError(f"'{it['name']}' starts for all users, which needs administrator rights. Turn it off in Task Manager > "
                              "Startup apps (Windows asks for permission there).")
    if it["enabled"] == enabled:
        return f"'{it['name']}' is already {'on' if enabled else 'off'} at startup."
    sub, name = it["id"].split(":", 2)[1:]
    with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, APPROVED + "\\" + sub, 0, reg.KEY_SET_VALUE) as k:
        reg.SetValueEx(k, name, 0, reg.REG_BINARY, approved_bytes(enabled))
    now = approved_state(_read_approved(reg, reg.HKEY_CURRENT_USER, sub, name))
    if now != enabled:
        raise RuntimeError(f"Windows didn't keep the change for '{it['name']}' (it still reads as {'on' if now else 'off'}).")
    return (f"'{it['name']}' will {'now' if enabled else 'no longer'} start when you sign in (checked). "
            + ("Nothing was deleted - turn it back on any time." if not enabled else ""))


def report(reg=None) -> str:
    rows = items(reg)
    if not rows:
        return "Nothing is set to start when you sign in."
    lines = [f"{'ON ' if r['enabled'] else 'off'}  {r['name']}  - {r['where']}" + ("" if r["changeable"] else " (needs administrator to change)")
             for r in rows]
    return f"{sum(r['enabled'] for r in rows)} of {len(rows)} startup items are on:\n" + "\n".join(lines)


def preview(args: dict) -> str:
    """For the approval card: exactly which item and command."""
    try:
        hits = find(str(args.get("name", "")))
    except Exception:  # noqa: BLE001
        hits = []
    on = str(args.get("enabled", "")).lower() in ("1", "true", "on", "yes")
    if len(hits) == 1:
        return f"turn {'ON' if on else 'OFF'} at startup: {hits[0]['name']} ({hits[0]['command'][:120]})"
    return f"turn {'on' if on else 'off'} at startup: {args.get('name', '?')}"

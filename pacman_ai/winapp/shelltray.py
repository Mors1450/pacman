"""Taskbar and system-tray control (blueprint 105) through UI Automation on the shell's own windows. No pixel guessing.

* `items()` lists what the taskbar and the notification area show, by UIA name: pinned/running app buttons, tray icons
  (including the hidden overflow, which Windows only reports while it is open), and the clock.
* `click(name)` invokes the ONE item whose name matches, through `uia.act`, so it gets the same checks as any UIA action:
  fresh resolution, unique, visible and enabled, and the per-app permission check (the taskbar belongs to explorer.exe).
  An ambiguous name raises a which-one question; it never picks the first match.
Windows 10 and 11 name these windows differently. Both are handled, and a missing taskbar is reported plainly.
"""
from __future__ import annotations

import ctypes
import re

SHELL_CLASSES = ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")
OVERFLOW_CLASSES = ("NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland")
CLICKABLE = {"Button", "MenuItem", "ListItem", "SplitButton", "TabItem"}


def _find(cls: str) -> list[int]:
    u = ctypes.windll.user32
    u.FindWindowExW.restype = ctypes.c_void_p
    u.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    out, h = [], None
    while True:
        h = u.FindWindowExW(None, h, cls, None)
        if not h:
            return out
        out.append(int(h))


def shell_windows() -> list[tuple[str, int]]:
    """[(label, hwnd)]: the main taskbar, taskbars on other monitors, and the tray overflow if it is open."""
    found = []
    for cls in SHELL_CLASSES + OVERFLOW_CLASSES:
        for h in _find(cls):
            found.append(("tray overflow" if cls in OVERFLOW_CLASSES else "taskbar" if cls == "Shell_TrayWnd" else "second taskbar", h))
    return found


def clean(name: str) -> str:
    """Taskbar names carry extras ('Discord - 2 running windows', 'Wi-Fi\\nInternet access'): first line, trimmed."""
    return re.sub(r"\s+", " ", str(name or "").splitlines()[0] if name else "").strip()


def items(elements_fn=None, windows=None) -> list[dict]:
    """[{name, type, where, hwnd}] for named, clickable shell items. Injectable for tests."""
    from . import uia
    elements_fn = elements_fn or (lambda h: uia.elements(h, 400, seconds=8.0))
    out, seen = [], set()
    for where, h in (shell_windows() if windows is None else windows):
        try:
            els = (elements_fn(h) or {}).get("elements") or []
        except Exception:  # noqa: BLE001 - one shell window not answering must not hide the others
            continue
        for e in els:
            n, t = clean(e.get("name", "")), e.get("type", "")
            if not n or t not in CLICKABLE or e.get("offscreen"):
                continue
            key = (where, n.lower())
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": n, "raw": e.get("name", ""), "type": t, "where": where, "hwnd": h, "aid": e.get("aid", "")})
    return out


def describe(found: list[dict]) -> str:
    if not found:
        return "I can't see the taskbar right now (no shell taskbar window answered)."
    groups: dict[str, list[str]] = {}
    for it in found:
        groups.setdefault(it["where"], []).append(it["name"])
    out = []
    for where, names in groups.items():
        out.append(f"{where.capitalize()} ({len(names)}): " + ", ".join(names[:40]))
    if "tray overflow" not in groups:
        out.append("(Hidden tray icons only show up while the overflow is open - say 'click show hidden icons' first.)")
    return "\n".join(out)


def click(name: str, found: list[dict] | None = None, act=None) -> str:
    from .uia import act as _act
    from ..core.actions import needs_choice
    act = act or _act
    want = clean(name).lower()
    if not want:
        raise ValueError("say which taskbar or tray item, e.g. 'Discord' or 'Show hidden icons'")
    found = items() if found is None else found
    exact = [i for i in found if i["name"].lower() == want]
    hits = exact or [i for i in found if want in i["name"].lower()]
    if not hits:
        raise LookupError(f"nothing called '{name}' on the taskbar or in the tray" + (" (hidden icons appear after 'show hidden icons')" if found else ""))
    if len(hits) > 1:
        raise needs_choice(LookupError, f"Which one did you mean for '{name}'?", "name", [h["name"] for h in hits[:8]],
                           [f"{h['name']} ({h['where']})" for h in hits[:8]])
    it = hits[0]
    sel = {"aid": it["aid"]} if it["aid"] else {"name": it["raw"]}
    act("invoke", sel, it["hwnd"])
    return f"Clicked '{it['name']}' on the {it['where']}."

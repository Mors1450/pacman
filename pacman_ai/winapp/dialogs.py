"""Pop-ups that block an app (blueprint 113/120 recovery): any dialog or message box a window has open - 'Save changes?',
'File already exists', an error box, a confirmation - found generically (the windows it OWNS, win32 GW_OWNER, or a dialog
that is itself in front), read through UI Automation (its message text and buttons), and answered only by pressing one
of ITS OWN buttons by name, with approval, then checked closed. Nothing app-specific: it works for any app that uses
standard windows. Password and sign-in dialogs are read but never answered; UAC runs on a secure desktop Pakman can't
reach, and that is never worked around."""
from __future__ import annotations

import time

NEVER_ANSWER = ("consent.exe", "credentialuibroker.exe", "lockapp.exe", "logonui.exe")


def _read(hwnd: int, elements=None) -> dict:
    from . import uia
    res = (elements or uia.elements)(hwnd, 200)
    win = res.get("window") or {}
    els = res.get("elements") or []
    texts, buttons, password = [], [], False
    for e in els:
        t, name = str(e.get("type") or "").lower(), str(e.get("name") or "").strip()
        if e.get("password") or "password" in t:
            password = True
        if not name or e.get("offscreen"):
            continue
        if t == "text" and name not in texts:
            texts.append(name[:400])
        elif t in ("button", "splitbutton") and e.get("enabled", True) and name not in buttons and name.lower() not in ("close", "minimize", "maximize", "help"):
            buttons.append(name[:80])
    return {"hwnd": int(hwnd), "title": str(win.get("title") or ""), "class": str(win.get("class") or ""),
            "pid": int(win.get("pid") or 0), "text": texts[:12], "buttons": buttons[:10], "password": password}


def blocking(hwnd: int | None = None, owned=None, foreground=None, identity=None, elements=None) -> list[dict]:
    """The dialogs blocking `hwnd` (default: the window in front). A dialog that is itself in front counts too."""
    from ..core import observe
    target = int(hwnd or (foreground or observe.foreground_hwnd)() or 0)
    if not target:
        return []
    found = [d["hwnd"] for d in (owned or observe.owned_dialogs)(target)]
    if not found:
        ident = (identity or observe.window_identity)(target)
        if str(ident.get("class") or "") == "#32770":
            found = [target]
    out = []
    for h in found[:4]:
        try:
            out.append(_read(h, elements))
        except Exception as e:  # noqa: BLE001 - a dialog that vanished while being read
            out.append({"hwnd": h, "title": "", "text": [], "buttons": [], "error": str(e)[:120]})
    return out


def describe(dlgs: list[dict]) -> str:
    if not dlgs:
        return "No dialog is blocking the window in front."
    out = []
    for d in dlgs:
        s = f"A dialog '{d['title'] or 'untitled'}' is open"
        if d.get("text"):
            s += ": " + " ".join(d["text"])[:500]
        s += ". Buttons: " + (", ".join(d["buttons"]) if d.get("buttons") else "none I can press")
        if d.get("password"):
            s += ". It asks for a password, so I'll leave it to you"
        out.append(s + ".")
    return "\n".join(out)


def answer(button: str, hwnd: int | None = None, *, dialogs=None, act=None, exists=None, proc_name=None, wait: float = 4.0) -> str:
    """Press ONE named button of the dialog blocking `hwnd` (default: the window in front) and check the dialog closed."""
    from . import uia
    dlgs = dialogs if dialogs is not None else blocking(hwnd)
    if not dlgs:
        return "No dialog is open, so I didn't press anything."
    if len(dlgs) > 1:
        return "More than one dialog is open; say which: " + describe(dlgs)
    d = dlgs[0]
    exe = ""
    try:
        exe = (proc_name or __import__("pacman_ai.winapp.desktop_win", fromlist=["_proc_name"])._proc_name)(d["hwnd"]) or ""
    except Exception:  # noqa: BLE001
        exe = ""
    if d.get("password") or str(exe).lower() in NEVER_ANSWER:
        return f"'{d['title']}' asks for a password or sign-in, so I won't answer it. Please do that one yourself."
    want = str(button or "").strip().lower().replace("’", "'")
    hits = [b for b in d.get("buttons", []) if b.lower().replace("&", "").replace("’", "'") == want]
    if not hits:
        hits = [b for b in d.get("buttons", []) if want and want in b.lower().replace("&", "").replace("’", "'")]
    if len(hits) != 1:
        return (f"The dialog '{d['title']}' has no single button matching '{button}'. " if not hits else "That matches more than one button. ") + describe([d])
    (act or uia.act)("invoke", {"name": hits[0], "type": "Button"}, d["hwnd"])
    alive = exists or (lambda h: bool(__import__("ctypes").windll.user32.IsWindowVisible(int(h))))
    end = time.time() + wait
    while time.time() < end:
        if not alive(d["hwnd"]):
            return f"Pressed '{hits[0]}' in '{d['title']}' (checked: the dialog closed)."
        time.sleep(0.15)
    return f"I pressed '{hits[0]}' in '{d['title']}', but the dialog is still open."

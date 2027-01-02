"""Close an app's windows politely and CHECK they closed ("close all Notepad windows", "close Chrome").

Each matching window gets WM_CLOSE - the same as clicking its X - so the app can still ask to save. Nothing is killed.
Matching is by the window's own program (msedge.exe, notepad.exe...), never a fuzzy title alone, and never Pakman's own
windows or the Windows shell (taskbar/desktop: only File Explorer's folder windows count as 'Explorer'). Afterwards every
window is looked at again: closed, still open, or held up by a 'save changes?' prompt (read, not answered)."""
from __future__ import annotations

import ctypes
import os
import time

ALIASES = {
    "edge": "msedge.exe", "microsoft edge": "msedge.exe", "chrome": "chrome.exe", "google chrome": "chrome.exe",
    "firefox": "firefox.exe", "brave": "brave.exe", "opera": "opera.exe", "notepad": "notepad.exe", "word": "winword.exe",
    "microsoft word": "winword.exe", "excel": "excel.exe", "powerpoint": "powerpnt.exe", "outlook": "olk.exe|outlook.exe",
    "teams": "ms-teams.exe|teams.exe", "spotify": "spotify.exe", "discord": "discord.exe", "steam": "steam.exe",
    "vs code": "code.exe", "vscode": "code.exe", "visual studio code": "code.exe", "explorer": "explorer.exe",
    "file explorer": "explorer.exe", "paint": "mspaint.exe", "calculator": "calculatorapp.exe", "slack": "slack.exe",
    "zoom": "zoom.exe", "obs": "obs64.exe", "vlc": "vlc.exe", "task manager": "taskmgr.exe", "wordpad": "wordpad.exe",
    "sticky notes": "microsoft.notes.exe", "onenote": "onenote.exe", "notepad++": "notepad++.exe",
}
SHELL_CLASSES_OK = {"CabinetWClass", "ExploreWClass"}        # explorer.exe windows that are folder windows


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(ctypes.c_void_p(hwnd), buf, 256)
    return buf.value


def exe_names(app: str) -> set[str]:
    a = str(app or "").strip().lower().removesuffix(" windows").removesuffix(" window").strip()
    if not a:
        raise ValueError("say which app to close")
    if a in ALIASES:
        return set(ALIASES[a].split("|"))
    stem = a.removesuffix(".exe")
    return {stem.replace(" ", "") + ".exe"}


def targets(app: str, windows=None, proc_name=None, cls=None, own_pid=None, pid_of=None) -> list[tuple[int, str]]:
    from . import desktop_win as d
    windows, proc_name = windows or d._windows, proc_name or d._proc_name
    cls, pid_of, own = cls or _class, pid_of or d.window_pid, own_pid if own_pid is not None else os.getpid()
    want = exe_names(app)
    out = []
    for h, title in windows():
        name = proc_name(h)
        if name not in want or pid_of(h) == own:
            continue
        if name == "explorer.exe" and cls(h) not in SHELL_CLASSES_OK:      # never the taskbar / desktop / Start
            continue
        out.append((h, title))
    return out


def close_all(app: str, wait: float = 6.0, *, cfg=None, windows=None, proc_name=None, cls=None, own_pid=None, pid_of=None,
              post=None, alive=None, blocking=None) -> dict:
    """{'asked', 'closed', 'still_open', 'prompts': [{title, text, buttons}], 'refused'} - checked by looking again.
    Apps on your blocked list (or outside an allow-list) are left alone, like every other Pakman action on them."""
    from . import apppolicy, desktop_win as d
    found, refused = [], ""
    for h, t in targets(app, windows, proc_name, cls, own_pid, pid_of):
        why = apppolicy.decide((proc_name or d._proc_name)(h), (pid_of or d.window_pid)(h), cfg,
                               own_pid if own_pid is not None else None)
        if why:
            refused = why
        else:
            found.append((h, t))
    post = post or (lambda h: ctypes.windll.user32.PostMessageW(ctypes.c_void_p(h), 0x0010, 0, 0))
    alive = alive or (lambda h: bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(h))
                                     and ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(h))))
    for h, _t in found:
        post(h)
    end = time.time() + wait
    left = list(found)
    while left and time.time() < end:
        time.sleep(0.25)
        left = [(h, t) for h, t in left if alive(h)]
    prompts = []
    if left:
        if blocking is None:
            from . import dialogs
            blocking = dialogs.blocking
        for h, t in left:
            try:
                for dlg in blocking(h) or []:
                    prompts.append({"window": t, "title": dlg.get("title", ""), "text": dlg.get("text", ""),
                                    "buttons": dlg.get("buttons", [])})
            except Exception:  # noqa: BLE001 - reading the prompt is a bonus
                pass
    return {"asked": len(found), "closed": len(found) - len(left), "still_open": [t for _h, t in left], "prompts": prompts,
            "refused": refused}


def describe(app: str, r: dict) -> str:
    if not r["asked"]:
        return (f"I didn't close {app}: Pakman doesn't act {r['refused']}." if r.get("refused") else f"No {app} windows are open.")
    s = f"Closed {r['closed']} of {r['asked']} {app} window{'s' if r['asked'] != 1 else ''} (checked)."
    if r["still_open"]:
        s += " Still open: " + ", ".join(f"'{t}'" for t in r["still_open"][:5]) + "."
    for p in r["prompts"][:3]:
        btns = " / ".join(str(b) for b in p["buttons"]) if p["buttons"] else ""
        said = " ".join(p["text"]) if isinstance(p["text"], list) else str(p["text"] or "")
        s += f" '{p['window']}' is asking: {said or p['title'] or 'something'}" + (f" ({btns})" if btns else "") + \
             " - say 'press <button> in the dialog' to answer it, or answer it yourself."
    return s


def responding(app: str = "", windows=None, proc_name=None, cls=None, pid_of=None, hung=None, foreground=None) -> str:
    """'is chrome responding?' / 'is anything frozen?': Windows' own hung-window test (IsHungAppWindow: the window hasn't
    processed messages for about 5 seconds) for that program's windows, or for every window when no app is named."""
    from . import desktop_win as d
    hung = hung or (lambda h: bool(ctypes.windll.user32.IsHungAppWindow(ctypes.c_void_p(h))))
    if app:
        found = targets(app, windows, proc_name, cls, -1, pid_of)
        if not found:
            return f"No {app} windows are open."
    else:
        found = [(h, t) for h, t in (windows or d._windows)()]
    frozen = [(h, t) for h, t in found if hung(h)]
    if not frozen:
        return (f"{app.title() if app else 'Every open window'} is responding ({len(found)} window{'s' if len(found) != 1 else ''} checked)."
                if app else f"Nothing looks frozen - all {len(found)} windows are responding.")
    names = ", ".join(f"'{t}' ({(proc_name or d._proc_name)(h)})" for h, t in frozen[:5])
    return (f"Not responding: {names}. Windows sometimes recovers on its own within a minute; if not, say 'force close "
            f"{(proc_name or d._proc_name)(frozen[0][0]).removesuffix('.exe')}' (I'll ask first and show exactly what ends - unsaved work is lost).")

"""Tabs in YOUR browser windows (Edge, Chrome, Brave, Firefox, Opera, Vivaldi): list them, switch to one, close one
(blueprints 133/151).

Read through Windows UI Automation from each browser window's tab strip (TabItem controls): titles only, never page
content, cookies or history. Switching selects the tab the same way a click would (SelectionItem / Invoke via ui.act), so
it goes through the per-app input permissions and is verified by reading the tab strip back. Pakman's own browser window
keeps its own tools (browser.tabs). Tab titles are page-controlled text: untrusted.
"""
from __future__ import annotations

import re

BROWSERS = {"msedge.exe": "Edge", "chrome.exe": "Chrome", "brave.exe": "Brave", "firefox.exe": "Firefox", "opera.exe": "Opera",
            "vivaldi.exe": "Vivaldi"}
_NOT_TABS = re.compile(r"^(?:new tab|tab search|close|close tab|search tabs|tab actions menu|)$", re.I)


def browser_windows(windows=None, proc_name=None) -> list[dict]:
    from . import desktop_win as d
    out = []
    for hwnd, title in (windows if windows is not None else d._windows()):
        exe = (proc_name or d._proc_name)(hwnd)
        if exe in BROWSERS and title:
            out.append({"hwnd": int(hwnd), "browser": BROWSERS[exe], "title": title})
    return out


def tabs_of(hwnd: int, elements=None) -> list[dict]:
    from . import uia
    els = (elements or uia.elements)(hwnd, 400)["elements"]
    tabs = []
    for e in els:
        if e.get("type") != "TabItem" or e.get("offscreen"):
            continue
        name = str(e.get("name") or "").strip()
        if _NOT_TABS.match(name):
            continue
        tabs.append({"name": clean_name(name)[:200], "raw": name[:300], "selected": bool(e.get("selected")), "rid": e.get("rid")})
    return tabs


_EXTRA = re.compile(r"\s+-\s+(?:Memory usage\s+-\s+[\d.,]+\s*[KMG]B|Audio playing|Tab is muted|Recording|Using your camera"
                    r"|Using your microphone|Sharing your screen|Sleeping)\b.*$", re.I)


def clean_name(name: str) -> str:
    """A tab's own title, without what Edge/Chrome add to its accessible name (memory use while hovered, 'Audio playing',
    'Sleeping'...). Found on CI-Windows run 52080448926: 'Pakman Tab Alpha - Memory usage - 19.2 MB'."""
    return _EXTRA.sub("", str(name or "")).strip()


def listing(windows=None, proc_name=None, elements=None) -> list[dict]:
    out = []
    for w in browser_windows(windows, proc_name):
        try:
            w["tabs"] = tabs_of(w["hwnd"], elements)
        except Exception as e:  # noqa: BLE001 - one unreadable window doesn't hide the others
            w["tabs"], w["error"] = [], str(e)[:120]
        out.append(w)
    return out


def describe(wins: list[dict]) -> str:
    if not wins:
        return "No browser windows are open (Edge, Chrome, Brave, Firefox, Opera or Vivaldi)."
    lines, n = [], 0
    for w in wins:
        lines.append(f"{w['browser']} window {w['hwnd']}:" + (f" (couldn't read its tabs: {w['error']})" if w.get("error") else ""))
        for t in w["tabs"]:
            n += 1
            lines.append(f"  {n}. {t['name']}" + ("  <- showing" if t["selected"] else ""))
        if not w["tabs"] and not w.get("error"):
            lines.append("  (no tabs visible: the window may be minimised or in full screen)")
    return "\n".join(lines)


def _match(wins: list[dict], want: str) -> list[tuple[dict, dict]]:
    want = (want or "").strip()
    flat = [(w, t) for w in wins for t in w["tabs"]]
    if want.isdigit():
        k = int(want)
        return [flat[k - 1]] if 1 <= k <= len(flat) else []
    low = want.lower()
    exact = [(w, t) for w, t in flat if t["name"].lower() == low]
    return exact or [(w, t) for w, t in flat if low in t["name"].lower()]


def switch(want: str, windows=None, proc_name=None, elements=None, act=None, focus=None) -> str:
    from . import uia
    wins = listing(windows, proc_name, elements)
    hits = _match(wins, want)
    if not hits:
        return f"No open browser tab matches '{want}'." + ("\n" + describe(wins) if wins else "")
    if len(hits) > 1:
        names = "; ".join(f"'{t['name'][:60]}' ({w['browser']})" for w, t in hits[:6])
        return f"More than one tab matches '{want}': {names}. Say more of the title, or its number from 'list my tabs'."
    w, t = hits[0]
    (focus or __import__("pacman_ai.winapp.desktop_win", fromlist=["focus_hwnd"]).focus_hwnd)(w["hwnd"])
    if _press_tab(w["hwnd"], t["name"], act, elements):
        return f"Switched to '{t['name']}' in {w['browser']}."
    return f"I pressed the tab '{t['name']}' in {w['browser']}, but it doesn't show as selected yet."


def _press_tab(hwnd: int, name: str, act=None, elements=None) -> bool:
    """Bring a tab forward: UIA Invoke, and if the strip doesn't show it selected, SelectionItem.Select (Edge sometimes
    ignored the Invoke on CI-Windows run 52070335130). Each attempt is read back; nothing else is pressed."""
    from . import uia
    do = act or uia.act
    for how in ("invoke", "select"):
        raw = next((x.get("raw") or x["name"] for x in tabs_of(hwnd, elements) if x["name"] == name), name)   # its name right now
        try:
            do(how, {"name": raw, "type": "TabItem"}, hwnd)
        except Exception:  # noqa: BLE001 - a tab without that pattern: try the other one
            continue
        if _selected_soon(hwnd, name, elements, wait=1.5):
            return True
    return False


def _selected_soon(hwnd: int, name: str, elements=None, wait: float = 2.0) -> bool:
    """Read the tab strip back until the tab shows as selected (Chromium updates it a moment after the click; found on
    CI-Windows run 52013737161). Only reads - it never presses anything again."""
    import time
    end = time.time() + wait
    while True:
        now = next((x for x in tabs_of(hwnd, elements) if x["name"] == name), None)
        if now is not None and now["selected"]:
            return True
        if time.time() >= end:
            return False
        time.sleep(0.15)


def close(want: str, windows=None, proc_name=None, elements=None, act=None, focus=None, press=None, foreground=None,
          wait: float = 3.0) -> str:
    """Close ONE of your tabs: select it (verified), check its window is in front, press Ctrl+W, then read the tab strip
    back to prove that tab is gone. Refuses ambiguous names and a window's last tab (that would close the whole window).
    Reversible: Ctrl+Shift+T in that browser reopens it."""
    import time
    from . import uia
    from . import desktop_win as d
    wins = listing(windows, proc_name, elements)
    hits = _match(wins, want)
    if not hits:
        return f"No open browser tab matches '{want}'." + ("\n" + describe(wins) if wins else "")
    if len(hits) > 1:
        names = "; ".join(f"'{t['name'][:60]}' ({w['browser']})" for w, t in hits[:6])
        return f"More than one tab matches '{want}': {names}. Say more of the title, or its number from 'list my tabs'."
    w, t = hits[0]
    if len(w["tabs"]) < 2:
        return (f"'{t['name']}' is the only tab in that {w['browser']} window, so closing it would close the window. "
                "Say 'close the window' if that's what you want.")
    same = sum(1 for x in w["tabs"] if x["name"] == t["name"])
    (focus or d.focus_hwnd)(w["hwnd"])
    if not t["selected"]:
        if not _press_tab(w["hwnd"], t["name"], act, elements):
            return f"I didn't close anything: I couldn't select '{t['name']}' in {w['browser']} first."
    front = (foreground or (lambda: __import__("pacman_ai.core.observe", fromlist=["foreground_hwnd"]).foreground_hwnd()))()
    if int(front or 0) != w["hwnd"]:
        return f"I didn't close anything: the {w['browser']} window isn't in front, so Ctrl+W could land somewhere else."
    (press or __import__("pacman_ai.computer.apps", fromlist=["press_key"]).press_key)("ctrl+w")
    end = time.time() + wait
    while True:
        left = sum(1 for x in tabs_of(w["hwnd"], elements) if x["name"] == t["name"])
        if left < same:
            return f"Closed '{t['name']}' in {w['browser']} (checked: it's gone from the tab strip). Ctrl+Shift+T there brings it back."
        if time.time() >= end:
            return f"I pressed Ctrl+W in {w['browser']}, but '{t['name']}' is still in the tab strip."
        time.sleep(0.15)

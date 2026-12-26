"""Tabs in YOUR browser windows (Edge, Chrome, Brave, Firefox, Opera, Vivaldi): list them and switch to one (blueprint 133).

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
        tabs.append({"name": name[:200], "selected": bool(e.get("selected")), "rid": e.get("rid")})
    return tabs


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
    (act or uia.act)("invoke", {"name": t["name"], "type": "TabItem"}, w["hwnd"])
    after = tabs_of(w["hwnd"], elements)
    now = next((x for x in after if x["name"] == t["name"]), None)
    if now is not None and now["selected"]:
        return f"Switched to '{t['name']}' in {w['browser']}."
    return f"I pressed the tab '{t['name']}' in {w['browser']}, but it doesn't show as selected yet."

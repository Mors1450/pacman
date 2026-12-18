"""Observe API (blueprint 71-77, M1): one timestamped, source-labelled snapshot of the window Pakman is about to work with.

Every fact says where it came from:
  * win32  - window handle, title, class, process id, program (grounded: read from Windows)
  * uia    - controls from Windows UI Automation: automation id, runtime id, name, type, rectangle, enabled/visible/focus,
             toggle/value state (grounded; password-field values are never read)
  * ocr    - text recognised from a screenshot (a GUESS: it can misread, and it is never used to pick a click target)
  * screenshot - the image file the OCR came from
Private windows (incognito browsers, password managers) get window identity only: no controls, text or screenshot.

Snapshots are kept per window for a short time so a later action can tell whether the control it targets is still the one
that was observed (runtime id / rectangle): see winapp/uia.act. A snapshot older than `max_age` is stale and must not be
trusted - call observe() again (re-observe after every important action, blueprint 112)."""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

STALE_AFTER = 30.0                                      # seconds: older observations are not reused for an action


@dataclass
class Snapshot:
    ts: float
    window: dict = field(default_factory=dict)          # source: win32 (+ uia for framework/rect)
    private: bool = False
    elements: list = field(default_factory=list)         # source: uia
    ocr_text: str = ""                                    # source: ocr (guess)
    screenshot: str = ""                                  # source: screenshot
    sources: list = field(default_factory=list)
    problems: list = field(default_factory=list)          # what could not be read, and why

    def age(self, now: float | None = None) -> float:
        return (now or time.time()) - self.ts

    def stale(self, max_age: float = STALE_AFTER, now: float | None = None) -> bool:
        return self.age(now) > max_age

    def find(self, sel: dict) -> list[dict]:
        """Elements in this snapshot that match a uia.selector() dict."""
        out = []
        for e in self.elements:
            if sel.get("aid") and e.get("aid") != sel["aid"]:
                continue
            if sel.get("name") and e.get("name") != sel["name"]:
                continue
            if not sel.get("aid") and not sel.get("name"):
                continue
            if sel.get("type") and e.get("type") != sel["type"]:
                continue
            out.append(e)
        return out

    def to_text(self, max_elements: int = 60) -> str:
        """Readable, labelled, for the model and the user. Untrusted: names and text come from the window itself."""
        w = self.window
        lines = [f"Observed at {time.strftime('%H:%M:%S', time.localtime(self.ts))} (sources: {', '.join(self.sources) or 'none'})",
                 f"[win32] window {w.get('hwnd')}: '{w.get('title', '')}' - {w.get('exe') or '?'} (pid {w.get('pid')}, class {w.get('class') or '?'})"
                 + (" - in front" if w.get("foreground") else "")]
        if self.private:
            lines.append("(private window: its contents are not read)")
        shown = [e for e in self.elements if not e.get("offscreen") and e.get("rect")]
        for e in shown[:max_elements]:
            state = [s for s, on in (("disabled", not e.get("enabled", True)), ("focused", e.get("focused"))) if on]
            if "toggle" in e:
                state.append(f"toggle={e['toggle']}")
            if e.get("value") not in (None, ""):
                state.append(f"value='{str(e['value'])[:80]}'")
            ident = f"#{e['aid']} " if e.get("aid") else ""
            lines.append(f"[uia] {e.get('type')} {ident}'{str(e.get('name', ''))[:80]}' at {e.get('rect')}" + (f" ({', '.join(state)})" if state else ""))
        if len(shown) > max_elements:
            lines.append(f"[uia] ... {len(shown) - max_elements} more")
        if self.ocr_text:
            lines.append("[ocr, may misread] " + self.ocr_text[:1500])
        for p in self.problems:
            lines.append(f"(not read: {p})")
        return "\n".join(lines)


_cache: dict[int, Snapshot] = {}
_lock = threading.Lock()


def remember(snap: Snapshot) -> None:
    hwnd = int(snap.window.get("hwnd") or 0)
    if hwnd:
        with _lock:
            _cache[hwnd] = snap
            for k in [k for k, v in _cache.items() if v.ts < snap.ts - STALE_AFTER * 4]:
                _cache.pop(k, None)


def last(hwnd: int, max_age: float = STALE_AFTER) -> Snapshot | None:
    with _lock:
        s = _cache.get(int(hwnd or 0))
    return s if s is not None and not s.stale(max_age) else None


def observed_element(hwnd: int, sel: dict, max_age: float = STALE_AFTER) -> dict | None:
    """The element as it was last observed in that window (only if the observation is fresh and the match is unique)."""
    s = last(hwnd, max_age)
    hits = s.find(sel) if s else []
    return hits[0] if len(hits) == 1 else None


def window_identity(hwnd: int) -> dict:
    """win32 facts about a window: title, program, pid, class, foreground. Windows only."""
    import ctypes
    from ctypes import wintypes

    from ..winapp import awareness
    title, exe, pid = awareness.window_info(hwnd)
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetForegroundWindow.restype = wintypes.HWND
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    fg = u.GetForegroundWindow()
    return {"hwnd": int(hwnd), "title": title, "exe": exe, "pid": int(pid), "class": buf.value, "foreground": bool(fg) and int(fg) == int(hwnd)}


def find_window(title: str = "", windows=None) -> int:
    """The ONE visible window whose title matches (exact first, then substring); the window in front when no title is given.
    Several matches are refused with their titles - Pakman never guesses which window was meant."""
    title = str(title or "").strip()
    if not title:
        h = foreground_hwnd()
        if not h:
            raise RuntimeError("there is no window in front")
        return h
    if windows is None:
        from ..winapp import desktop_win
        windows = desktop_win._windows()
    exact = [h for h, t in windows if t.lower() == title.lower()]
    hits = exact or [h for h, t in windows if title.lower() in t.lower()]
    if not hits:
        raise RuntimeError(f"no open window titled like '{title}'")
    if len(hits) > 1:
        titles = [t for h, t in windows if h in hits][:6]
        raise RuntimeError(f"'{title}' matches {len(hits)} windows ({'; '.join(titles)}) - say which one")
    return hits[0]


def check_ui(window: str, sel: dict, prop: str, expected: str, match: str = "equals", observe_fn=None) -> tuple[str, str]:
    """A read-only UI postcondition for missions: ('passed'|'failed'|'unverified', evidence). The control is found in a FRESH
    observation of the one matching window; a type-only selector is allowed here when exactly one control matches."""
    if prop not in ("name", "value", "toggle", "enabled"):
        return "unverified", f"unknown property '{prop}'"
    try:
        hwnd = find_window(window)
    except RuntimeError as e:
        return "failed", str(e)
    snap = (observe_fn or observe)(hwnd)
    if snap.private:
        return "unverified", "that window is private, so its contents are not read"
    if "uia" not in snap.sources:
        return "unverified", "UI Automation could not read the window: " + "; ".join(snap.problems)[:200]
    hits = snap.find(sel) if (sel.get("aid") or sel.get("name")) else [e for e in snap.elements if e.get("type") == sel.get("type")]
    if len(hits) != 1:
        return "failed", f"{len(hits)} controls match {sel} in '{snap.window.get('title', '')}'"
    have = str(hits[0].get(prop, ""))
    ok = (expected in have) if match == "contains" else (have == expected)
    shown = have if len(have) <= 80 else have[:77] + "..."
    return ("passed" if ok else "failed"), f"[uia] {sel} {prop} = '{shown}' in '{snap.window.get('title', '')}' at {time.strftime('%H:%M:%S', time.localtime(snap.ts))}"


def crop_to_window(path: str, rect, origin=None) -> str:
    """Cut a full-desktop screenshot down to the observed window (privacy: unrelated windows aren't read). Keeps the full image
    only when the window's rectangle is unknown. `origin` = the virtual screen's top-left (multi-monitor); read from Windows."""
    if not rect or len(rect) != 4 or rect[2] <= 0 or rect[3] <= 0:
        return path
    from PIL import Image
    if origin is None:
        try:
            import ctypes
            gm = ctypes.windll.user32.GetSystemMetrics
            origin = (gm(76), gm(77))                                      # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
        except (AttributeError, OSError):
            origin = (0, 0)
    x, y, w, h = (int(v) for v in rect)
    with Image.open(path) as im:
        box = (max(0, x - origin[0]), max(0, y - origin[1]), min(im.width, x - origin[0] + w), min(im.height, y - origin[1] + h))
        if box[2] <= box[0] or box[3] <= box[1]:
            return path
        out = path[:-4] + "-window.png" if path.lower().endswith(".png") else path + "-window.png"
        im.crop(box).save(out)
    try:
        os.remove(path)                                                    # the full-desktop image is not kept
    except OSError:
        pass
    return out


def foreground_hwnd() -> int:
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetForegroundWindow.restype = wintypes.HWND
    return int(u.GetForegroundWindow() or 0)


def observe(hwnd: int | None = None, *, uia: bool = True, ocr: bool = False, max_elements: int = 250,
            identity=None, uia_elements=None, ocr_fn=None, private_fn=None, now=time.time) -> Snapshot:
    """Observe one window (default: the one in front). The callables are injectable for unit tests; on Windows they default to
    the real win32 / UI Automation / OCR implementations."""
    from ..winapp import awareness
    from ..winapp import uia as U
    identity = identity or window_identity
    uia_elements = uia_elements or U.elements
    private_fn = private_fn or (lambda title, exe: awareness.describe(title, exe)["private"])
    hwnd = int(hwnd or 0) or foreground_hwnd()
    snap = Snapshot(ts=now())
    if not hwnd:
        snap.problems.append("there is no window in front")
        return snap
    try:
        snap.window = identity(hwnd)
        snap.sources.append("win32")
    except Exception as e:  # noqa: BLE001
        snap.window = {"hwnd": hwnd}
        snap.problems.append(f"window identity: {type(e).__name__}: {e}")
    snap.private = bool(private_fn(snap.window.get("title", ""), snap.window.get("exe", "")))
    if snap.private:
        remember(snap)
        return snap
    if uia:
        try:
            res = uia_elements(hwnd, max_elements)
            snap.elements = list(res.get("elements") or [])
            w = res.get("window") or {}
            snap.window.setdefault("class", w.get("class"))
            snap.window["rect"] = w.get("rect")
            snap.window["framework"] = w.get("framework")
            if w.get("pid") and snap.window.get("pid") and int(w["pid"]) != int(snap.window["pid"]):
                snap.problems.append("UI Automation answered for a different process than the window - controls dropped")
                snap.elements = []
            else:
                snap.sources.append("uia")
        except Exception as e:  # noqa: BLE001
            snap.problems.append(f"UI Automation: {getattr(e, 'code', type(e).__name__)}: {e}")
    if ocr:
        try:
            if ocr_fn is None:
                from ..computer import screenshot
                from ..intel import vision
                path = screenshot.capture()
                path = crop_to_window(path, snap.window.get("rect"))       # only this window: not the rest of the screen
                snap.screenshot = path
                snap.sources.append("screenshot")
                snap.ocr_text = (vision.ocr(path) or "").strip()
            else:
                snap.ocr_text = (ocr_fn() or "").strip()
            if snap.ocr_text:
                snap.sources.append("ocr")
        except Exception as e:  # noqa: BLE001
            snap.problems.append(f"OCR: {type(e).__name__}: {e}")
    remember(snap)
    return snap

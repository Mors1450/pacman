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
        lines += ["[overview] " + x for x in overview(self)]
        shown = [e for e in self.elements if not e.get("offscreen") and e.get("rect")]
        for e in shown[:max_elements]:
            state = [s for s, on in (("disabled", not e.get("enabled", True)), ("focused", e.get("focused"))) if on]
            if "toggle" in e:
                state.append(f"toggle={e['toggle']}")
            if e.get("selected"):
                state.append("selected")
            if e.get("range"):
                state.append(f"value={e['range'][0]:g} of {e['range'][1]:g}..{e['range'][2]:g}")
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
    return {"hwnd": int(hwnd), "title": title, "exe": exe, "pid": int(pid), "class": buf.value, "foreground": bool(fg) and int(fg) == int(hwnd),
            "dialogs": owned_dialogs(hwnd)}


def owned_dialogs(hwnd: int) -> list[dict]:
    """Visible windows OWNED by this window - the dialogs, message boxes and pickers it has open (win32 GetWindow(GW_OWNER))."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.GetWindow.argtypes, u.GetWindow.restype = [wintypes.HWND, ctypes.c_uint], wintypes.HWND
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    out: list[dict] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _lp):
        if u.IsWindowVisible(h) and int(u.GetWindow(h, 4) or 0) == int(hwnd):                 # GW_OWNER
            t, c = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, t, 256)
            u.GetClassNameW(h, c, 256)
            out.append({"hwnd": int(h), "title": t.value, "class": c.value, "message_box": c.value == "#32770"})
        return True
    u.EnumWindows(proto(each), 0)
    return out[:8]


TOAST_CLASS = "Windows.UI.Core.CoreWindow"
TOAST_HOSTS = ("shellexperiencehost.exe", "startmenuexperiencehost.exe", "explorer.exe")


def visible_toasts(windows=None, identity=None, uia_elements=None, private_fn=None) -> list[dict]:
    """Windows notifications showing on screen right now (blueprint 74): shell-hosted CoreWindow pop-ups. Their text is read
    through UI Automation (no screenshot). A notification whose text names a private app is reported but not read.
    The callables are injectable; on Windows they default to win32 enumeration, window_identity and UIA."""
    if windows is None:
        if not _is_windows():
            return []
        windows = _toplevel_classes
    identity = identity or window_identity
    if uia_elements is None:
        from ..winapp import uia as U
        uia_elements = U.elements
    if private_fn is None:
        from ..winapp import awareness
        private_fn = lambda title, exe: awareness.describe(title, exe)["private"]   # noqa: E731
    out = []
    for hwnd, cls, title in windows():
        if cls != TOAST_CLASS:
            continue
        try:
            who = identity(hwnd)
        except Exception:  # noqa: BLE001
            continue
        if str(who.get("exe", "")).lower().rsplit("\\", 1)[-1] not in TOAST_HOSTS:
            continue
        try:
            els = (uia_elements(hwnd, 40) or {}).get("elements") or []
        except Exception:  # noqa: BLE001
            els = []
        texts = [str(e.get("name") or "").strip() for e in els if e.get("type") in ("Text", "Button", "Pane", "Group", "ListItem")
                 and str(e.get("name") or "").strip()]
        texts = [t for i, t in enumerate(texts) if t not in texts[:i] and t.lower() not in ("close", "dismiss", "notification settings")]
        if not texts:
            continue
        joined = " - ".join(texts[:4])[:240]
        private = bool(private_fn(joined, ""))
        out.append({"hwnd": int(hwnd), "title": title, "text": "" if private else joined, "private": private})
    return out[:4]


def _is_windows() -> bool:
    import os
    return os.name == "nt"


def _toplevel_classes():
    """(hwnd, class, title) for visible top-level windows - class names only, no process lookups (cheap)."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    out = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _lp):
        if u.IsWindowVisible(h):
            c, t = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(256)
            u.GetClassNameW(h, c, 128)
            u.GetWindowTextW(h, t, 256)
            out.append((int(h), c.value, t.value))
        return True
    u.EnumWindows(proto(each), 0)
    return out


def overview(snap: Snapshot) -> list[str]:
    """What kinds of things are in the window, grouped (blueprint 74): open dialogs, tabs (which one is selected), menus, fields,
    buttons, check boxes, progress and status-bar indicators. Pure; only UIA/win32 facts, never guesses."""
    if snap.private:
        return []
    shown = [e for e in snap.elements if not e.get("offscreen") and e.get("rect")]
    by = lambda *types: [e for e in shown if e.get("type") in types]   # noqa: E731
    nm = lambda e: str(e.get("name") or e.get("aid") or "(no name)")[:50]   # noqa: E731
    out = []
    for t in snap.window.get("toasts") or []:
        out.append("Notification showing: " + (f"'{t['text']}'" if t.get("text") else "from a private app (not read)"))
    for d in snap.window.get("dialogs") or []:
        out.append(f"Open {'message box' if d.get('message_box') else 'dialog'}: '{d.get('title', '')}' - it is waiting for an answer")
    tabs = by("TabItem")
    if tabs:
        out.append("Tabs: " + ", ".join(nm(t) + (" (selected)" if t.get("selected") else "") for t in tabs[:12]))
    menus = by("MenuItem", "MenuBar", "Menu")
    if menus:
        out.append("Menus: " + ", ".join(nm(m) for m in menus if m.get("type") == "MenuItem")[:300])
    fields = by("Edit", "ComboBox", "Document")
    if fields:
        out.append(f"Fields ({len(fields)}): " + ", ".join(nm(f) + (" (password, not read)" if f.get("password") else "") for f in fields[:10]))
    buttons = by("Button", "SplitButton", "Hyperlink")
    if buttons:
        off = [b for b in buttons if not b.get("enabled", True)]
        out.append(f"Buttons ({len(buttons)}): " + ", ".join(nm(b) for b in buttons[:15]) + (f"; greyed out: {', '.join(nm(b) for b in off[:6])}" if off else ""))
    checks = by("CheckBox", "RadioButton")
    if checks:
        out.append("Options: " + ", ".join(nm(c) + (f" = {c['toggle']}" if "toggle" in c else " (selected)" if c.get("selected") else "") for c in checks[:12]))
    for p in by("ProgressBar", "Slider"):
        r = p.get("range")
        if r and len(r) == 3 and r[2] > r[1]:
            pct = round(100 * (r[0] - r[1]) / (r[2] - r[1]))
            out.append(f"{'Progress' if p.get('type') == 'ProgressBar' else 'Slider'} '{nm(p)}': {pct}%" + (" (finished)" if p.get("type") == "ProgressBar" and pct >= 100 else ""))
        else:
            out.append(f"{p.get('type')} '{nm(p)}' (no value exposed)")
    for sb in by("StatusBar"):
        x, y, w, h = sb["rect"]
        inside = [nm(t) for t in shown if t is not sb and t.get("type") == "Text" and t.get("rect")
                  and x <= t["rect"][0] < x + w and y <= t["rect"][1] < y + h]
        text = "; ".join(inside) or (sb.get("name") or "")
        out.append(f"Status bar: '{text}'" if text else "Status bar (empty)")
    return out


def find_window(title: str = "", windows=None) -> int:
    """The ONE visible window whose title matches (exact first, then substring); the window in front when no title is given.
    Several matches: the one in front if it is one of them, otherwise refused with their titles - Pakman never guesses."""
    title = str(title or "").strip()
    if not title:
        h = foreground_hwnd()
        if not h:
            raise RuntimeError("there is no window in front")
        return h
    if title.isdigit():                                       # a window number Pakman reported (e.g. a menu that just opened)
        from ..winapp import desktop_win
        if not desktop_win.window_exists(int(title)):
            raise RuntimeError(f"window {title} is gone (it may have closed)")
        return int(title)
    if windows is None:
        from ..winapp import desktop_win
        windows = desktop_win._windows()
    exact = [h for h, t in windows if t.lower() == title.lower()]
    hits = exact or [h for h, t in windows if title.lower() in t.lower()]
    if not hits:
        raise RuntimeError(f"no open window titled like '{title}'")
    if len(hits) > 1:
        try:
            front = foreground_hwnd()
        except Exception:  # noqa: BLE001
            front = 0
        if front in hits:                                     # 'open notepad and type X': the one just opened is in front -
            return front                                      # the window you are looking at, not a guess among the others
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


# ------------------------------------------------------------------ "where do I click?" (blueprint 74/76)
SYNONYMS = {
    "save": {"save", "save as", "keep", "store"}, "open": {"open", "browse", "load"}, "close": {"close", "exit", "quit", "x", "cancel"},
    "settings": {"settings", "options", "preferences", "setup", "configure", "properties"}, "search": {"search", "find", "look up"},
    "delete": {"delete", "remove", "trash", "discard"}, "add": {"add", "new", "create", "plus", "insert"}, "print": {"print"},
    "send": {"send", "submit", "post"}, "ok": {"ok", "okay", "yes", "confirm", "apply", "done"}, "back": {"back", "previous", "return"},
    "next": {"next", "continue", "forward"}, "help": {"help", "support", "about"}, "share": {"share", "export"},
    "undo": {"undo", "revert"}, "refresh": {"refresh", "reload", "update"}, "sign in": {"sign in", "log in", "login"},
}
ACTIONABLE = {"Button", "MenuItem", "Hyperlink", "CheckBox", "RadioButton", "TabItem", "ListItem", "SplitButton", "ComboBox", "TreeItem"}
_STOP = {"the", "a", "an", "to", "for", "on", "in", "of", "my", "this", "that", "do", "i", "where", "click", "button", "find", "is",
         "how", "can", "me", "it", "here", "setting", "option", "field", "box", "tab", "menu", "link", "please", "want"}


def _words(t: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-z0-9]+", str(t or "").lower()) if w not in _STOP}


def where(snap: Snapshot, goal: str, limit: int = 3) -> dict:
    """Controls in an observed window that match what the owner wants to do, best first. Grounded: only controls UI Automation
    reported (name, type, id, rectangle) - never guessed from pixels. Pure (works on a Snapshot)."""
    want = _words(goal)
    ex = set(want)
    for key, alts in SYNONYMS.items():                       # 'store the file' also finds 'Save'; 'preferences' finds 'Settings'
        if want & _words(" ".join(alts)) or key in want:
            ex |= _words(" ".join(alts)) | {key}
    field_wanted = bool(_words(goal) & {"type", "enter", "write", "fill", "name", "address", "email", "text"}) or "field" in str(goal).lower()
    scored, greyed = [], []
    for e in snap.elements:
        if e.get("offscreen") or not e.get("rect") or e.get("password"):
            continue
        name = str(e.get("name") or "")
        toks = _words(name) | _words(e.get("aid", ""))
        if not toks:
            continue
        hit = len(want & toks) * 2 + len((ex - want) & toks)
        if name.lower().strip() and name.lower().strip() in str(goal).lower():
            hit += 2
        if not hit:
            continue
        t = e.get("type")
        hit += 1 if (t in ACTIONABLE and not field_wanted) or (t in ("Edit", "ComboBox", "Document") and field_wanted) else 0
        (scored if e.get("enabled", True) else greyed).append((hit, e))
    scored.sort(key=lambda h: -h[0])
    greyed.sort(key=lambda h: -h[0])
    w = snap.window.get("rect") or [0, 0, 0, 0]

    def place(e):
        x, y, ww, hh = e["rect"]
        cx, cy = x + ww // 2, y + hh // 2
        if w[2] > 0 and w[3] > 0:
            v = "top" if cy < w[1] + w[3] / 3 else "bottom" if cy > w[1] + 2 * w[3] / 3 else "middle"
            h = "left" if cx < w[0] + w[2] / 3 else "right" if cx > w[0] + 2 * w[2] / 3 else "centre"
            area = f"{v} {h}" if (v, h) != ("middle", "centre") else "centre"
        else:
            area = "?"
        return {"type": e.get("type"), "name": e.get("name"), "aid": e.get("aid", ""), "center": [cx, cy], "area": area}
    return {"window": snap.window.get("title", ""), "matches": [place(e) for _, e in scored[:limit]],
            "greyed_out": [place(e) for _, e in greyed[:2]], "private": snap.private, "ts": snap.ts}


def where_text(res: dict, goal: str) -> str:
    """One honest answer for the owner (and the model). Pure."""
    if res.get("private"):
        return "That window is private, so I don't read it."
    m, g = res.get("matches") or [], res.get("greyed_out") or []
    if not m:
        extra = f" There is a greyed-out {g[0]['type'].lower()} '{g[0]['name']}' ({g[0]['area']}), so it isn't available right now." if g else ""
        return f"I can't find anything for '{goal}' in '{res.get('window', '')}'.{extra}"
    first = m[0]
    out = [f"In '{res.get('window', '')}': the {first['type'].lower()} '{first['name']}' at the {first['area']} of the window "
           f"(screen point {first['center'][0]}, {first['center'][1]}" + (f", id #{first['aid']}" if first["aid"] else "") + ")."]
    if len(m) > 1:
        out.append("Also: " + "; ".join(f"{x['type'].lower()} '{x['name']}' ({x['area']})" for x in m[1:]) + ".")
    if g:
        out.append(f"Greyed out right now: {g[0]['type'].lower()} '{g[0]['name']}'.")
    out.append("Say 'click it' and I'll press it through UI Automation and check what happens.")
    return " ".join(out)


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


def user_window(own_pid: int | None = None, foreground=None, next_window=None, pid_of=None, usable=None, mine=None) -> int:
    """The window the user is working in: the one in front, or - when that is Pakman's own window (you typed the request
    there) - the next visible, titled, non-minimised window below it in the z-order. 0 when there is none."""
    import ctypes
    own = os.getpid() if own_pid is None else own_pid
    u = ctypes.windll.user32 if (next_window is None or pid_of is None or usable is None) else None
    if next_window is None:
        u.GetWindow.restype = ctypes.c_void_p
        next_window = lambda h: int(u.GetWindow(ctypes.c_void_p(h), 2) or 0)          # noqa: E731 - GW_HWNDNEXT
    if pid_of is None:
        def pid_of(h):
            pid = ctypes.c_ulong()
            u.GetWindowThreadProcessId(ctypes.c_void_p(h), ctypes.byref(pid))
            return int(pid.value)
    if usable is None:
        def usable(h):
            if not (u.IsWindowVisible(ctypes.c_void_p(h)) and not u.IsIconic(ctypes.c_void_p(h))
                    and u.GetWindowTextLengthW(ctypes.c_void_p(h)) > 0 and not u.GetWindow(ctypes.c_void_p(h), 4)):   # no owner
                return False
            buf = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(ctypes.c_void_p(h), buf, 64)
            return buf.value not in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")   # not the desktop/taskbar
    if mine is None:
        if u is not None:
            def mine(h):                                     # Pakman's window is an Edge --app window: another process
                return pid_of(h) == own or is_pakman_app_window(h)
        else:
            mine = lambda h: pid_of(h) == own                # noqa: E731 - injected test doubles
    h = int((foreground or foreground_hwnd)() or 0)
    if h and not mine(h):
        return h
    seen = 0
    while h and seen < 500:
        h, seen = next_window(h), seen + 1
        if h and usable(h) and not mine(h):
            return h
    return 0


PAKMAN_TITLES = ("pakman", "pakman companion")


def is_pakman_app_window(h: int, title_of=None, proc_of=None) -> bool:
    """Pakman's own window: an Edge/WebView 'app' window showing Pakman's page (title exactly 'Pakman')."""
    try:
        if title_of is None or proc_of is None:
            from ..winapp import desktop_win
            title_of = title_of or (lambda hh: next((t for w, t in desktop_win._windows() if w == hh), ""))
            proc_of = proc_of or desktop_win._proc_name
        return str(title_of(h) or "").strip().lower() in PAKMAN_TITLES and str(proc_of(h) or "").lower() in (
            "msedge.exe", "msedgewebview2.exe", "pakman.exe")
    except Exception:  # noqa: BLE001 - unknown is 'not Pakman'
        return False


def observe(hwnd: int | None = None, *, uia: bool = True, ocr: bool = False, max_elements: int = 250,
            identity=None, uia_elements=None, ocr_fn=None, private_fn=None, now=time.time, toasts=None) -> Snapshot:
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
    try:                                       # notifications on screen right now (they are not part of the window in front)
        snap.window["toasts"] = toasts() if toasts is not None else visible_toasts(private_fn=private_fn)
    except Exception as e:  # noqa: BLE001
        snap.problems.append(f"notifications: {type(e).__name__}: {e}")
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

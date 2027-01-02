"""Native Windows UI Automation (UIAutomationCore COM, the API Inspect.exe uses) through ctypes vtable calls - no extra packages.

Why not the .NET System.Windows.Automation client that uia.nodes()/invoke() use through PowerShell: on CI-Windows it exposed every
control of a WinForms window as a nameless-type 'Pane' with no Invoke/Toggle/Value patterns (its client-side proxies don't
recognise WindowsForms10.* window classes). The native COM client maps them to Button / CheckBox / Edit / Text with patterns.

Every call runs in its own short-lived MTA thread (UI Automation's recommended apartment) and returns plain dicts; COM pointers
never leave this module. Contract and error codes: see winapp/uia.act / uia.elements."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import POINTER, byref, c_int, c_void_p, wintypes

CONTROL_TYPES = {50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
                 50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
                 50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider", 50016: "Spinner",
                 50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip",
                 50023: "Tree", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
                 50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane", 50034: "Header",
                 50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator"}
KEEP = {"Button", "Hyperlink", "Edit", "CheckBox", "RadioButton", "ComboBox", "MenuItem", "TabItem", "ListItem", "SplitButton",
        "TreeItem", "Slider", "Spinner", "Text", "Document", "MenuBar", "Menu", "Tab", "List", "Tree", "ToolBar", "StatusBar", "DataItem",
        "ProgressBar"}
SELECTABLE = {"TabItem", "ListItem", "RadioButton", "TreeItem", "DataItem"}
RANGED = {"ProgressBar", "Slider", "Spinner"}
TOGGLE = {0: "Off", 1: "On", 2: "Indeterminate"}

# pattern id -> interface id
INVOKE, VALUE, RANGE, EXPAND, SELITEM, TOGGLEP = 10000, 10002, 10003, 10005, 10010, 10015
IIDS = {RANGE: "{59213f4f-7346-49e5-b120-80555987a148}", INVOKE: "{fb377fbe-8ea6-46d5-9c73-6499642d3059}", TOGGLEP: "{94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70}",
        VALUE: "{a94cd8b1-0844-4cd6-9d2d-640537ab39e9}", SELITEM: "{a8efa66a-0fda-421a-9194-38021f3578ea}",
        EXPAND: "{619be086-1f4e-4ee4-bafa-210128738730}"}
CLSID_CUIAutomation = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
IID_IUIAutomation = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"
TreeScope_Descendants = 4


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]



def same_value(got, want) -> bool:
    """A control's value matches what was set. Rich-edit boxes report a trailing line break (Character Map gave 'Pakman\\r'
    for 'Pakman' on CI-Windows run 52063802816), so trailing CR/LF don't count; anything else must be exact."""
    a, b = str(got if got is not None else ""), str(want if want is not None else "")
    return a == b or a.rstrip("\r\n") == b.rstrip("\r\n")

def _m(index: int, *argtypes):
    """A COM method by vtable index (same explicit-vtable style as winapp/audiodev.py); call it with the interface pointer first.
    A failing HRESULT raises OSError."""
    def call(obj, *args):
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *argtypes)(vtbl[index])(obj, *args)
    return call


def _release(obj) -> None:
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(vtbl[2])(obj)


class _Com:
    """One UI Automation session on the current thread (which must be in the MTA)."""

    def __init__(self):
        self.ole = ctypes.OleDLL("ole32")
        self.aut = ctypes.WinDLL("oleaut32")
        self.aut.SysStringLen.argtypes = [c_void_p]
        self.aut.SysStringLen.restype = ctypes.c_uint
        self.aut.SysFreeString.argtypes = [c_void_p]
        self.aut.SysAllocString.argtypes = [ctypes.c_wchar_p]
        self.aut.SysAllocString.restype = c_void_p
        self.aut.SafeArrayGetLBound.argtypes = [c_void_p, ctypes.c_uint, POINTER(ctypes.c_long)]
        self.aut.SafeArrayGetUBound.argtypes = [c_void_p, ctypes.c_uint, POINTER(ctypes.c_long)]
        self.aut.SafeArrayGetElement.argtypes = [c_void_p, POINTER(ctypes.c_long), c_void_p]
        self.aut.SafeArrayDestroy.argtypes = [c_void_p]
        self.user = ctypes.WinDLL("user32")
        self.user.IsWindow.argtypes = [wintypes.HWND]
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self._held: list[int] = []
        self.uia = c_void_p()
        self.ole.CoCreateInstance(byref(self.guid(CLSID_CUIAutomation)), None, 1, byref(self.guid(IID_IUIAutomation)), byref(self.uia))
        self.hold(self.uia)

    # ---- plumbing
    def guid(self, s: str) -> GUID:
        g = GUID()
        self.ole.CLSIDFromString(ctypes.c_wchar_p(s), byref(g))
        return g

    def hold(self, p) -> c_void_p:
        if p and p.value:
            self._held.append(p.value)
        return p

    def close(self) -> None:
        for v in reversed(self._held):
            try:
                _release(c_void_p(v))
            except OSError:
                pass
        self._held.clear()

    def bstr(self, el, index: int) -> str:
        out = c_void_p()
        _m(index, POINTER(c_void_p))(el, byref(out))
        if not out.value:
            return ""
        try:
            return ctypes.wstring_at(out.value, self.aut.SysStringLen(out))
        finally:
            self.aut.SysFreeString(out)

    def int_(self, el, index: int) -> int:
        out = c_int()
        _m(index, POINTER(c_int))(el, byref(out))
        return out.value

    def double(self, el, index: int) -> float:
        out = ctypes.c_double()
        _m(index, POINTER(ctypes.c_double))(el, byref(out))
        return out.value

    def bool_(self, el, index: int) -> bool:
        out = wintypes.BOOL()
        _m(index, POINTER(wintypes.BOOL))(el, byref(out))
        return bool(out.value)

    # ---- IUIAutomation
    def from_handle(self, hwnd: int) -> c_void_p:
        el = c_void_p()
        _m(6, wintypes.HWND, POINTER(c_void_p))(self.uia, wintypes.HWND(hwnd), byref(el))
        return self.hold(el)

    def descendants(self, root) -> list[c_void_p]:
        cond, arr = c_void_p(), c_void_p()
        _m(18, POINTER(c_void_p))(self.uia, byref(cond))                       # get_ControlViewCondition
        self.hold(cond)
        _m(6, c_int, c_void_p, POINTER(c_void_p))(root, TreeScope_Descendants, cond, byref(arr))    # IUIAutomationElement::FindAll
        if not arr.value:
            return []
        self.hold(arr)
        n = c_int()
        _m(3, POINTER(c_int))(arr, byref(n))
        out = []
        for i in range(n.value):
            el = c_void_p()
            _m(4, c_int, POINTER(c_void_p))(arr, i, byref(el))
            out.append(self.hold(el))
        return out

    # ---- IUIAutomationElement properties
    def runtime_id(self, el) -> str:
        psa = c_void_p()
        _m(4, POINTER(c_void_p))(el, byref(psa))
        if not psa.value:
            return ""
        try:
            lo, hi = ctypes.c_long(), ctypes.c_long()
            self.aut.SafeArrayGetLBound(psa, 1, byref(lo))
            self.aut.SafeArrayGetUBound(psa, 1, byref(hi))
            parts = []
            for i in range(lo.value, hi.value + 1):
                idx, v = ctypes.c_long(i), c_int()
                self.aut.SafeArrayGetElement(psa, byref(idx), byref(v))
                parts.append(str(v.value))
            return ".".join(parts)
        finally:
            self.aut.SafeArrayDestroy(psa)

    def type_(self, el) -> str:
        t = self.int_(el, 21)
        return CONTROL_TYPES.get(t, str(t))

    def pid(self, el) -> int:
        return self.int_(el, 20)

    def name(self, el) -> str:
        return self.bstr(el, 23)

    def aid(self, el) -> str:
        return self.bstr(el, 29)

    def rect(self, el):
        r = wintypes.RECT()
        _m(43, POINTER(wintypes.RECT))(el, byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        return None if w <= 0 or h <= 0 else [r.left, r.top, w, h]

    def pattern(self, el, pid: int) -> c_void_p | None:
        out = c_void_p()
        try:
            _m(14, c_int, POINTER(GUID), POINTER(c_void_p))(el, pid, byref(self.guid(IIDS[pid])), byref(out))
        except OSError:
            return None
        return self.hold(out) if out.value else None

    def info(self, el) -> dict:
        d = {"aid": self.aid(el), "rid": self.runtime_id(el), "name": self.name(el), "type": self.type_(el),
             "enabled": self.bool_(el, 28), "offscreen": self.bool_(el, 38), "focused": self.bool_(el, 26), "pid": self.pid(el),
             "password": self.bool_(el, 35), "rect": self.rect(el)}
        t = self.pattern(el, TOGGLEP)
        if t is not None:
            d["toggle"] = TOGGLE.get(self.int_(t, 4), "?")
        if d["type"] in SELECTABLE:
            s = self.pattern(el, SELITEM)
            if s is not None:
                d["selected"] = self.bool_(s, 6)                                   # IUIAutomationSelectionItemPattern::get_CurrentIsSelected
        if d["type"] in RANGED:
            r = self.pattern(el, RANGE)
            if r is not None:                                                      # IUIAutomationRangeValuePattern: Value 4, Maximum 6, Minimum 7
                d["range"] = [self.double(r, 4), self.double(r, 7), self.double(r, 6)]
        if not d["password"]:
            v = self.pattern(el, VALUE)
            if v is not None:
                d["value"] = self.bstr(v, 4)
        return d

    def window(self, root, hwnd: int) -> dict:
        fg = self.user.GetForegroundWindow()
        return {"hwnd": int(hwnd), "title": self.name(root), "class": self.bstr(root, 30), "pid": self.pid(root), "rect": self.rect(root),
                "foreground": bool(fg) and int(fg) == int(hwnd), "framework": self.bstr(root, 40)}

    def find(self, root, sel: dict, root_pid: int) -> list:
        hits = self._find(root, sel, root_pid, exact=True)
        if not hits and sel.get("name") and not sel.get("aid"):
            # People say "the name field" for a control labelled "Name:". Only when NOTHING matches exactly, compare names
            # ignoring case and a trailing ':' or '*'. Still equality (never 'contains'), and 2+ hits are refused as ambiguous.
            hits = self._find(root, sel, root_pid, exact=False)
        return hits

    def _find(self, root, sel: dict, root_pid: int, exact: bool) -> list:
        hits = []
        want = sel.get("name") if exact else same_name_key(sel.get("name"))
        for el in self.descendants(root):
            if sel.get("aid") and self.aid(el) != sel["aid"]:
                continue
            if sel.get("name") and (self.name(el) if exact else same_name_key(self.name(el))) != want:
                continue
            if sel.get("type") and self.type_(el) != sel["type"]:
                continue
            if self.pid(el) != root_pid:                                          # ownership: only this window's process
                continue
            hits.append(el)
        return hits


def same_name_key(name) -> str:
    """'Name:' / 'name' / 'NAME *' compare equal; 'Username' and 'Name' do not. Pure."""
    return str(name or "").strip().rstrip(":*").strip().casefold()


class Problem(Exception):
    def __init__(self, code: str, message: str, data: dict | None = None):
        super().__init__(message)
        self.code, self.data = code, data or {}


def _in_mta(fn, seconds: float):
    """Run fn(com) on a fresh MTA thread with its own UI Automation session; re-raise its error here."""
    box: dict = {}

    def run():
        ole = ctypes.OleDLL("ole32")
        try:
            ole.CoInitializeEx(None, 0)                                         # COINIT_MULTITHREADED
        except OSError as e:
            box["err"] = Problem("COM", f"couldn't start COM: {e}")
            return
        com = None
        try:
            com = _Com()
            box["out"] = fn(com)
        except Problem as e:
            box["err"] = e
        except OSError as e:
            box["err"] = Problem("COM", f"UI Automation call failed: {e}")
        except Exception as e:  # noqa: BLE001
            box["err"] = Problem("ERROR", f"{type(e).__name__}: {e}")
        finally:
            if com is not None:
                com.close()
            ctypes.OleDLL("ole32").CoUninitialize()
    t = threading.Thread(target=run, name="pakman-uia", daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise Problem("TIMEOUT", f"UI Automation didn't answer within {seconds:g} s")
    if "err" in box:
        raise box["err"]
    return box.get("out")


def _root(com: _Com, hwnd: int):
    hwnd = int(hwnd or 0) or int(com.user.GetForegroundWindow() or 0)
    if not hwnd or not com.user.IsWindow(wintypes.HWND(hwnd)):
        raise Problem("NO_WINDOW", "that window is gone (or there is no window in front)")
    root = com.from_handle(hwnd)
    return hwnd, root, com.pid(root)


def elements(hwnd: int | None, max_nodes: int, seconds: float) -> dict:
    def work(com: _Com):
        h, root, _pid = _root(com, hwnd)
        out, all_ = [], com.descendants(root)
        for el in all_:
            if len(out) >= max_nodes:
                break
            if com.type_(el) in KEEP:
                out.append(com.info(el))
        return {"ok": True, "window": com.window(root, h), "elements": out, "total": len(all_)}
    return _in_mta(work, seconds)


def element_at(x: int, y: int, seconds: float) -> dict:
    """What is at a screen point: the top-level window (handle, title, process) and the UIA element there."""
    def work(com: _Com):
        u = com.user
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
        u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, ctypes.c_uint], wintypes.HWND
        child = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        top = u.GetAncestor(child, 2) if child else None                        # GA_ROOT
        el = c_void_p()
        _m(7, wintypes.POINT, POINTER(c_void_p))(com.uia, wintypes.POINT(int(x), int(y)), byref(el))     # ElementFromPoint
        com.hold(el)
        info = com.info(el) if el.value else None
        win = {}
        if top:
            root = com.from_handle(int(top))
            win = com.window(root, int(top))
        return {"window": win, "element": info}
    return _in_mta(work, seconds)


def act(action: str, sel: dict, hwnd: int | None, observed: dict | None, value: str, expect: dict | None, wait: float, seconds: float) -> dict:
    def work(com: _Com):
        h, root, rpid = _root(com, hwnd)
        hits = com.find(root, sel, rpid)
        if not hits:
            raise Problem("NOT_FOUND", "no matching control in that window", {"window": com.window(root, h)})
        if len(hits) > 1:
            raise Problem("AMBIGUOUS", "more than one control matches", {"matches": [com.info(e) for e in hits[:8]]})
        el = hits[0]
        before = com.info(el)
        stale = moved = False
        if observed:
            stale = bool(observed.get("rid")) and observed["rid"] != before["rid"]
            o, b = observed.get("rect"), before["rect"]
            moved = bool(o and b and any(abs(int(o[i]) - int(b[i])) > 2 for i in range(4)))
        if before["offscreen"] or not before["rect"]:
            raise Problem("NOT_VISIBLE", "the control is not visible", {"before": before, "stale": stale})
        if not before["enabled"]:
            raise Problem("DISABLED", "the control is disabled", {"before": before, "stale": stale})
        how = ""
        if action == "invoke":
            for pid, label, idx in ((INVOKE, "InvokePattern", 3), (TOGGLEP, "TogglePattern", 3), (SELITEM, "SelectionItemPattern", 3)):
                p = com.pattern(el, pid)
                if p is not None:
                    _m(idx)(p)
                    how = label
                    break
            if not how:
                p = com.pattern(el, EXPAND)
                if p is not None:
                    _m(3 if com.int_(p, 5) == 0 else 4)(p)                     # Expand when collapsed, else Collapse
                    how = "ExpandCollapsePattern"
        elif action == "toggle":
            p = com.pattern(el, TOGGLEP)
            if p is not None:
                _m(3)(p)
                how = "TogglePattern"
        elif action == "select":
            p = com.pattern(el, SELITEM)
            if p is not None:
                _m(3)(p)
                how = "SelectionItemPattern"
        elif action == "set_value":
            if before["password"]:
                raise Problem("PASSWORD_FIELD", "Pakman never types into password fields", {"before": before})
            p = com.pattern(el, VALUE)
            if p is not None:
                if com.bool_(p, 5):
                    raise Problem("READ_ONLY", "the field is read-only", {"before": before})
                b = com.aut.SysAllocString(str(value))
                try:
                    _m(3, c_void_p)(p, b)
                finally:
                    com.aut.SysFreeString(b)
                how = "ValuePattern"
        elif action == "focus":
            _m(3)(el)
            how = "SetFocus"
        if not how:
            raise Problem("NO_PATTERN", f"the control has no UI Automation pattern for {action}", {"before": before})
        # re-observe: fresh lookups (never the old pointer), waiting for the expected postcondition if one was given
        deadline, met, seen, alive = time.time() + wait, None, None, True
        while True:
            alive = bool(com.user.IsWindow(wintypes.HWND(h)))
            if not alive or not expect:
                break
            x = com.find(root, expect, rpid)
            if len(x) == 1:
                seen = com.info(x[0])
                met = same_value(seen.get(expect["prop"]), expect["equals"])
            else:
                seen, met = {"matches": len(x)}, False
            if met or time.time() >= deadline:
                break
            time.sleep(0.05)
        after = None
        if alive:
            a = com.find(root, sel, rpid)
            after = com.info(a[0]) if len(a) == 1 else None
        return {"ok": True, "how": how, "stale": stale, "moved": moved, "before": before, "after": after, "window_alive": alive,
                "expect": {"met": bool(met), "seen": seen} if expect else None}
    return _in_mta(work, seconds)


# ------------------------------------------------------------------ blueprint 107: walk a menu path (File > Save As...)
def menu_key(name) -> str:
    """'&Save As...\\tCtrl+Shift+S' and 'save as' compare equal. Pure."""
    s = str(name or "").split("\t")[0].replace("&", "").strip()
    while s.endswith(("...", "…")):
        s = s[:-3].strip() if s.endswith("...") else s[:-1].strip()
    return " ".join(s.split()).casefold()


def _same_pid_windows(pid: int) -> dict:
    from .uia import top_windows
    return top_windows(pid)


def _left_open(pid: int, opened_by_us: set) -> list:
    """Menus of THAT app still on screen: classic Win32 menus (#32768) and the popup windows that appeared while we walked
    the path (WinForms ToolStripDropDown, WPF/WinUI popups have their own window classes)."""
    return [h for h, (c, _t) in _same_pid_windows(pid).items() if c == "#32768" or h in opened_by_us]


def _escape(com, pid: int, opened_by_us: set = frozenset()) -> None:
    """Close menus we left open: Esc goes to the open menu (it holds the keyboard). Only while a menu of THAT app is open."""
    for _ in range(4):
        if not _left_open(pid, set(opened_by_us)):
            return
        com.user.keybd_event(0x1B, 0, 0, 0)
        com.user.keybd_event(0x1B, 0, 2, 0)
        time.sleep(0.1)


def menu(hwnd: int | None, path: list[str], wait: float, seconds: float) -> dict:
    def work(com: _Com):
        h, root, rpid = _root(com, hwnd)
        before = _same_pid_windows(rpid)
        opened, trail, how = [], [], ""
        appeared: set = set()                                                 # popup windows that showed up during the walk
        try:
            for depth, label in enumerate(path):
                want, deadline = menu_key(label), time.time() + wait
                while True:
                    names, hits, rids = [], [], set()
                    now_open = _same_pid_windows(rpid)
                    appeared |= {x for x in now_open if x not in before}
                    pops = [com.from_handle(x) for x in now_open if x != h] if depth else []
                    for scope_list in ((pops, [root]) if depth else ([root],)):
                        for sc in scope_list:
                            for el in com.descendants(sc):
                                if com.type_(el) != "MenuItem" or com.pid(el) != rpid:
                                    continue
                                nm = com.name(el)
                                names.append(nm)
                                if menu_key(nm) == want:
                                    rid = com.runtime_id(el)
                                    if rid not in rids:
                                        rids.add(rid)
                                        hits.append(el)
                        if hits:
                            break                                              # an open menu wins over the window itself
                    if hits or time.time() >= deadline:
                        break
                    time.sleep(0.1)
                if not hits:
                    raise Problem("NOT_FOUND", f"no menu item '{label}'" + (f" under '{trail[-1]}'" if trail else ""),
                                  {"path": trail, "available": sorted({n for n in names if n})[:30]})
                if len(hits) > 1:
                    raise Problem("AMBIGUOUS", f"more than one menu item is called '{label}'",
                                  {"path": trail, "matches": [com.info(e) for e in hits[:6]]})
                el = hits[0]
                info = com.info(el)
                if not info["enabled"]:
                    raise Problem("DISABLED", f"'{info['name']}' is greyed out", {"path": trail})
                last = depth == len(path) - 1
                how = ""
                order = ((INVOKE, "invoke"), (TOGGLEP, "toggle"), (SELITEM, "select"), (EXPAND, "expand")) if last else \
                        ((EXPAND, "expand"), (INVOKE, "invoke"))
                for pat, label_ in order:
                    p = com.pattern(el, pat)
                    if p is None:
                        continue
                    if pat == EXPAND:
                        if com.int_(p, 5) == 0:                              # collapsed -> Expand
                            _m(3)(p)
                        opened.append(el)
                    else:
                        _m(3)(p)
                    how = label_
                    break
                if not how:
                    raise Problem("NO_PATTERN", f"'{info['name']}' can't be opened or pressed through UI Automation", {"path": trail})
                trail.append(info["name"])
        except Problem:
            for el in reversed(opened):                                       # leave nothing hanging open
                try:
                    p = com.pattern(el, EXPAND)
                    if p is not None:
                        _m(4)(p)
                except OSError:
                    pass
            appeared |= {x for x in _same_pid_windows(rpid) if x not in before}
            _escape(com, rpid, appeared)
            raise
        deadline, after = time.time() + wait, before
        while True:
            after = _same_pid_windows(rpid)
            still = [x for x, (c, _t) in after.items() if c == "#32768" or (x in appeared and x not in before)]
            if not still or how == "expand" or time.time() >= deadline:
                break
            time.sleep(0.1)
        new = [{"hwnd": x, "class": c, "title": t} for x, (c, t) in after.items()
               if x not in before and c != "#32768" and x not in appeared]                   # a dialog, not one of the menus
        return {"ok": True, "path": trail, "how": how, "menus_open": bool(still), "new_windows": new,
                "window_alive": bool(com.user.IsWindow(wintypes.HWND(h)))}
    return _in_mta(work, seconds)

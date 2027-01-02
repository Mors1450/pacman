"""Displays: list monitors (primary/secondary, resolution, scaling, orientation, refresh), change a mode safely, set the primary
display, and move/snap windows to a named monitor.

Windows APIs (user32/shcore through ctypes, nothing to install):
  EnumDisplayDevicesW + EnumDisplaySettingsExW   which displays exist and their current/available modes
  EnumDisplayMonitors + GetMonitorInfoW          where each monitor is on the desktop and its work area (minus the taskbar)
  GetDpiForMonitor                               the scaling Windows uses (96 dpi = 100 %)
  ChangeDisplaySettingsExW                       mode changes: CDS_TEST first, then a temporary change that is put back
                                                 automatically unless you say "keep it" (like Windows' own 15-second prompt)
  WmiMonitorID (CIM, read-only)                  the monitor's own model name, e.g. "DELL U2720Q"

Every change reads the display back afterwards; a change that Windows accepted but did not take effect is reported as a failure.
The ctypes layer is the `Win32` class; unit tests swap in a labelled fake (they are not Windows evidence)."""
from __future__ import annotations

import ctypes
import itertools
import os
import re
import threading
import time

from . import winps

# DISPLAY_DEVICE.StateFlags
ATTACHED, PRIMARY, MIRRORING = 0x1, 0x4, 0x8
# DEVMODE.dmFields
DM_POSITION, DM_ORIENTATION, DM_BPP, DM_WIDTH, DM_HEIGHT, DM_FREQ = 0x20, 0x80, 0x40000, 0x80000, 0x100000, 0x400000
# ChangeDisplaySettingsEx
CDS_UPDATEREGISTRY, CDS_TEST, CDS_SET_PRIMARY, CDS_NORESET = 0x1, 0x2, 0x10, 0x10000000
DISP = {0: "ok", 1: "Windows needs a restart for that mode", -1: "the display driver refused the change", -2: "that mode isn't supported by this display",
        -3: "Windows couldn't save the setting", -4: "invalid flags", -5: "invalid parameter", -6: "not possible with this multi-display setup"}
ORIENT = {0: "landscape", 1: "portrait", 2: "landscape (flipped)", 3: "portrait (flipped)"}
ORIENT_IN = {"landscape": 0, "portrait": 1, "landscape flipped": 2, "landscape (flipped)": 2, "flipped landscape": 2,
             "portrait flipped": 3, "portrait (flipped)": 3, "flipped portrait": 3, "0": 0, "90": 1, "180": 2, "270": 3}
ENUM_CURRENT = 0xFFFFFFFF


# ================================================================================================ ctypes layer (Windows only)
if os.name == "nt":
    from ctypes import wintypes

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", ctypes.c_wchar * 32), ("DeviceString", ctypes.c_wchar * 128),
                    ("StateFlags", wintypes.DWORD), ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]

    class DEVMODEW(ctypes.Structure):                      # the display variant of the DEVMODEW unions; sizeof must be 220
        _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
                    ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                    ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG), ("dmDisplayOrientation", wintypes.DWORD),
                    ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                    ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                    ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                    ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
                    ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
                    ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
                    ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", ctypes.c_wchar * 32)]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("ptMinPosition", wintypes.POINT),
                    ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", wintypes.RECT)]


class Win32:
    """The real Windows calls. Only constructed on Windows."""

    def __init__(self):
        winps.need_windows()
        from ctypes import wintypes as w
        self.u = ctypes.WinDLL("user32", use_last_error=True)       # our own handle: argtypes here don't affect other modules
        u = self.u
        u.EnumDisplayDevicesW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), w.DWORD]
        u.EnumDisplaySettingsExW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(DEVMODEW), w.DWORD]
        u.ChangeDisplaySettingsExW.argtypes = [w.LPCWSTR, ctypes.POINTER(DEVMODEW), w.HWND, w.DWORD, ctypes.c_void_p]
        u.ChangeDisplaySettingsExW.restype = ctypes.c_long
        self.MONENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
        u.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), self.MONENUMPROC, w.LPARAM]
        u.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
        u.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
        u.MonitorFromWindow.restype = w.HMONITOR
        u.GetWindowPlacement.argtypes = [w.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        u.SetWindowPlacement.argtypes = [w.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
        u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        u.IsWindow.argtypes = [w.HWND]
        u.IsZoomed.argtypes = [w.HWND]
        u.IsIconic.argtypes = [w.HWND]
        u.GetForegroundWindow.restype = w.HWND
        try:
            u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
            u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        except AttributeError:                                         # Windows 10 before 1607
            pass
        try:
            self.shcore = ctypes.WinDLL("shcore")
            self.shcore.GetDpiForMonitor.argtypes = [w.HMONITOR, ctypes.c_int, ctypes.POINTER(w.UINT), ctypes.POINTER(w.UINT)]
        except OSError:
            self.shcore = None

    # Physical pixels: without this a DPI-unaware thread sees scaled (virtualised) coordinates and 96 dpi everywhere.
    def per_monitor_aware(self):
        u = self.u

        class _Ctx:
            def __enter__(s):
                s.old = None
                try:
                    s.old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))     # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
                except (AttributeError, OSError):
                    pass
                return s

            def __exit__(s, *a):
                if s.old:
                    u.SetThreadDpiAwarenessContext(ctypes.c_void_p(s.old))
        return _Ctx()

    @staticmethod
    def _mode_dict(dm) -> dict:
        return {"width": int(dm.dmPelsWidth), "height": int(dm.dmPelsHeight), "hz": int(dm.dmDisplayFrequency), "bpp": int(dm.dmBitsPerPel),
                "orientation": int(dm.dmDisplayOrientation), "x": int(dm.dmPositionX), "y": int(dm.dmPositionY)}

    def adapters(self) -> list[dict]:
        out = []
        for i in itertools.count():
            dd = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
            if not self.u.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            mon = DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
            mon_ok = self.u.EnumDisplayDevicesW(dd.DeviceName, 0, ctypes.byref(mon), 0x1)      # EDD_GET_DEVICE_INTERFACE_NAME
            out.append({"device": dd.DeviceName, "adapter": dd.DeviceString, "flags": int(dd.StateFlags),
                        "monitor_string": mon.DeviceString if mon_ok else "", "monitor_id": mon.DeviceID if mon_ok else ""})
        return out

    def current_mode(self, device: str) -> dict | None:
        dm = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
        if not self.u.EnumDisplaySettingsExW(device, ENUM_CURRENT, ctypes.byref(dm), 0):
            return None
        return self._mode_dict(dm)

    def modes(self, device: str, limit: int = 2000) -> list[dict]:
        out = []
        for i in range(limit):
            dm = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
            if not self.u.EnumDisplaySettingsExW(device, i, ctypes.byref(dm), 0):
                break
            out.append(self._mode_dict(dm))
        return out

    def monitors(self) -> list[dict]:
        found = []

        def cb(hmon, _hdc, _rc, _l):
            mi = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
            if self.u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                dpi = 0
                if self.shcore is not None:
                    from ctypes import wintypes as w
                    dx, dy = w.UINT(), w.UINT()
                    if self.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:     # MDT_EFFECTIVE_DPI
                        dpi = int(dx.value)
                r, wk = mi.rcMonitor, mi.rcWork
                found.append({"hmonitor": int(hmon or 0), "device": mi.szDevice, "primary": bool(mi.dwFlags & 1), "dpi": dpi,
                              "rect": (r.left, r.top, r.right - r.left, r.bottom - r.top),
                              "work": (wk.left, wk.top, wk.right - wk.left, wk.bottom - wk.top)})
            return True
        with self.per_monitor_aware():
            self.u.EnumDisplayMonitors(None, None, self.MONENUMPROC(cb), 0)
        return found

    def change(self, device: str | None, mode: dict | None, flags: int) -> int:
        if mode is None:
            return int(self.u.ChangeDisplaySettingsExW(device, None, None, flags, None))
        dm = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
        fields = 0
        for key, attr, bit in (("width", "dmPelsWidth", DM_WIDTH), ("height", "dmPelsHeight", DM_HEIGHT), ("hz", "dmDisplayFrequency", DM_FREQ),
                               ("orientation", "dmDisplayOrientation", DM_ORIENTATION)):
            if mode.get(key) is not None:
                setattr(dm, attr, int(mode[key]))
                fields |= bit
        if mode.get("x") is not None and mode.get("y") is not None:
            dm.dmPositionX, dm.dmPositionY = int(mode["x"]), int(mode["y"])
            fields |= DM_POSITION
        dm.dmFields = fields
        return int(self.u.ChangeDisplaySettingsExW(device, ctypes.byref(dm), None, flags, None))

    # ---- windows
    def foreground(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def window_monitor(self, hwnd: int) -> int:
        return int(self.u.MonitorFromWindow(hwnd, 2) or 0)                   # MONITOR_DEFAULTTONEAREST

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        from ctypes import wintypes as w
        r = w.RECT()
        with self.per_monitor_aware():
            if not self.u.GetWindowRect(hwnd, ctypes.byref(r)):
                raise RuntimeError("that window has gone")
        return r.left, r.top, r.right - r.left, r.bottom - r.top

    def window_state(self, hwnd: int) -> str:
        return "minimized" if self.u.IsIconic(hwnd) else "maximized" if self.u.IsZoomed(hwnd) else "normal"

    def place(self, hwnd: int, rect: tuple[int, int, int, int], state: str = "normal") -> None:
        if not self.u.IsWindow(hwnd):
            raise RuntimeError("that window has gone")
        with self.per_monitor_aware():
            self.u.ShowWindow(hwnd, 9)                                       # SW_RESTORE first: a maximized window ignores SetWindowPos
            x, y, w_, h = rect
            if not self.u.SetWindowPos(hwnd, None, int(x), int(y), int(w_), int(h), 0x0004 | 0x0010 | 0x0040):   # NOZORDER|NOACTIVATE|SHOW
                raise RuntimeError(f"Windows refused to move the window (error {ctypes.get_last_error()})")
            if state == "maximized":
                self.u.ShowWindow(hwnd, 3)
            elif state == "minimized":
                self.u.ShowWindow(hwnd, 6)

    def monitor_names(self) -> dict[str, str]:
        """PnP instance prefix ('DISPLAY\\DEL4104\\5&...') -> the monitor's model name from its EDID (WmiMonitorID)."""
        script = r"""
$o = @{}
Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction Stop | ForEach-Object {
  $n = (($_.UserFriendlyName | Where-Object { $_ -gt 0 } | ForEach-Object { [char]$_ }) -join '').Trim()
  if ($n) { $o[[string]$_.InstanceName] = $n }
}
$o | ConvertTo-Json -Compress
"""
        try:
            return dict(winps.run_json(script, timeout=15) or {})
        except RuntimeError:
            return {}


# ================================================================================================ pure logic (tested anywhere)
def pnp_prefix(monitor_id: str) -> str:
    r"""'\\?\DISPLAY#DEL4104#5&2a0a0d0c&0&UID4352#{e6f07b5f-...}' -> 'DISPLAY\DEL4104\5&2a0a0d0c&0&UID4352'"""
    parts = (monitor_id or "").replace("\\\\?\\", "").split("#")
    return "\\".join(parts[:3]).upper() if len(parts) >= 3 else ""


def friendly_name(adapter: dict, names: dict[str, str]) -> str:
    pre = pnp_prefix(adapter.get("monitor_id", ""))
    if pre:
        for inst, name in names.items():
            if inst.upper().startswith(pre):
                return name
    return adapter.get("monitor_string") or adapter.get("adapter") or adapter.get("device", "")


def build(api, with_names: bool = True) -> list[dict]:
    """Every display attached to the desktop, numbered 1..n left to right (top to bottom on ties)."""
    adapters = [a for a in api.adapters() if a["flags"] & ATTACHED and not a["flags"] & MIRRORING]
    mons = {m["device"]: m for m in api.monitors()}
    names = api.monitor_names() if with_names else {}
    out = []
    for a in adapters:
        mode = api.current_mode(a["device"]) or {}
        m = mons.get(a["device"], {})
        dpi = int(m.get("dpi") or 0)
        out.append({"device": a["device"], "name": friendly_name(a, names), "adapter": a.get("adapter", ""),
                    "primary": bool(a["flags"] & PRIMARY) or bool(m.get("primary")),
                    "width": mode.get("width"), "height": mode.get("height"), "hz": mode.get("hz"),
                    "orientation": ORIENT.get(mode.get("orientation", 0), "landscape"), "orientation_code": mode.get("orientation", 0),
                    "scale_pct": round(dpi * 100 / 96) if dpi else None, "dpi": dpi or None,
                    "x": mode.get("x", (m.get("rect") or (0, 0))[0]), "y": mode.get("y", (m.get("rect") or (0, 0))[1]),
                    "rect": m.get("rect"), "work": m.get("work"), "hmonitor": m.get("hmonitor")})
    out.sort(key=lambda d: (d["x"] if d["x"] is not None else 0, d["y"] if d["y"] is not None else 0))
    for i, d in enumerate(out, 1):
        d["number"] = i
    return out


def describe(d: dict) -> str:
    scale = f", scaling {d['scale_pct']}%" if d.get("scale_pct") else ""
    return (f"Display {d['number']}{' (primary)' if d['primary'] else ''}: {d['name']} [{d['device']}] - "
            f"{d['width']}x{d['height']} @ {d['hz']} Hz, {d['orientation']}{scale}, at ({d['x']},{d['y']})")


def resolve(displays: list[dict], name: str) -> dict:
    """'1', 'display 2', 'primary', 'secondary'/'other', 'left'/'right', a model name like 'dell', or '\\\\.\\DISPLAY2'."""
    if not displays:
        raise RuntimeError("Windows reports no active displays")
    n = re.sub(r"\b(?:the|my|monitor|screen|display)\b", " ", str(name or "").strip().lower())
    n = re.sub(r"\s+", " ", n).strip()
    if n in ("", "primary", "main"):
        return next(d for d in displays if d["primary"]) if any(d["primary"] for d in displays) else displays[0]
    words = {"first": 1, "one": 1, "second": 2, "two": 2, "2nd": 2, "third": 3, "three": 3, "3rd": 3, "fourth": 4, "four": 4}
    num = words.get(n) or (int(n) if n.isdigit() else None)
    if num is not None:
        for d in displays:
            if d["number"] == num:
                return d
        raise RuntimeError(f"there is no display {num}; this PC has {len(displays)}")
    if n in ("secondary", "other", "next", "external"):
        others = [d for d in displays if not d["primary"]]
        if len(others) == 1:
            return others[0]
        if not others:
            raise RuntimeError("there is only one display")
        from ..core.actions import needs_choice              # a mission asks you which display instead of failing
        raise needs_choice(RuntimeError, "Which display?", "display", [str(d["number"]) for d in others], [describe(d) for d in others])
    if n in ("left", "leftmost"):
        return displays[0]
    if n in ("right", "rightmost"):
        return displays[-1]
    m = re.search(r"display(\d+)$", n.replace("\\", "").replace(".", ""))
    if m:
        for d in displays:
            if d["device"].lower().endswith("display" + m.group(1)):
                return d
    hits = [d for d in displays if n in str(d["name"]).lower() or n in str(d["adapter"]).lower()]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        from ..core.actions import needs_choice
        raise needs_choice(RuntimeError, f"More than one display matches '{name}'. Which one?", "display",
                           [str(d["number"]) for d in hits], [describe(d) for d in hits])
    raise RuntimeError(f"no display matches '{name}'. Displays: " + "; ".join(describe(d) for d in displays))


def parse_orientation(v) -> int | None:
    if v in (None, ""):
        return None
    key = str(v).strip().lower()
    if key not in ORIENT_IN:
        raise ValueError("orientation is landscape, portrait, landscape flipped or portrait flipped")
    return ORIENT_IN[key]


def plan_mode(cur: dict, available: list[dict], width=None, height=None, hz=None, orientation=None) -> dict:
    """The exact target mode, checked against the modes the driver lists. Rotating between landscape and portrait swaps width/height."""
    tgt_o = cur["orientation"] if orientation is None else int(orientation)
    w = int(width) if width not in (None, "", 0) else None
    h = int(height) if height not in (None, "", 0) else None
    if (w is None) != (h is None):
        raise ValueError("give both width and height, e.g. 1920x1080")
    if w is None:
        w, h = cur["width"], cur["height"]
        if (tgt_o % 2) != (cur["orientation"] % 2):
            w, h = h, w
    want_hz = int(hz) if hz not in (None, "", 0) else None
    # Drivers list modes in landscape terms; a portrait mode is a landscape mode with the sides swapped.
    lw, lh = (h, w) if tgt_o % 2 else (w, h)
    fits = [m for m in available if (m["width"], m["height"]) in ((lw, lh), (w, h))]
    if not fits:
        sizes = sorted({(m["width"], m["height"]) for m in available}, reverse=True)[:12]
        raise ValueError(f"{w}x{h} isn't offered by this display. Offered: " + ", ".join(f"{a}x{b}" for a, b in sizes))
    rates = sorted({m["hz"] for m in fits})
    if want_hz is None:
        want_hz = cur["hz"] if cur["hz"] in rates else max(rates)
    elif want_hz not in rates:
        raise ValueError(f"{want_hz} Hz isn't offered at {w}x{h}. Offered: " + ", ".join(f"{r} Hz" for r in rates))
    return {"width": w, "height": h, "hz": want_hz, "orientation": tgt_o}


def same_mode(a: dict | None, b: dict) -> bool:
    return bool(a) and all(a.get(k) == b.get(k) for k in ("width", "height", "hz", "orientation"))


def primary_positions(displays: list[dict], new_primary: str) -> dict[str, tuple[int, int]]:
    """Windows puts the primary display at (0,0); every other display keeps its place relative to it."""
    target = next(d for d in displays if d["device"] == new_primary)
    ox, oy = target["x"], target["y"]
    return {d["device"]: (d["x"] - ox, d["y"] - oy) for d in displays}


def target_rect(win: tuple[int, int, int, int], src_work: tuple[int, int, int, int], dst_work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Same relative place and size on the other monitor, clamped so the window fits."""
    wx, wy, ww, wh = win
    sx, sy, sw, sh = src_work
    dx, dy, dw_, dh = dst_work
    nw, nh = min(dw_, max(200, round(ww * dw_ / max(1, sw)))), min(dh, max(150, round(wh * dh / max(1, sh))))
    fx, fy = (wx - sx) / max(1, sw), (wy - sy) / max(1, sh)
    nx = min(max(dx, dx + round(fx * dw_)), dx + dw_ - nw)
    ny = min(max(dy, dy + round(fy * dh)), dy + dh - nh)
    return nx, ny, nw, nh


# ================================================================================================ the service the tools use
class Displays:
    """Pending mode changes are kept here; each has a timer that puts the old mode back unless confirm() runs first."""

    def __init__(self, api=None, audit=None, clock=time.time, timer=threading.Timer):
        self._api = api
        self.audit = audit
        self.clock = clock
        self.timer = timer
        self.pending: dict | None = None
        self.lock = threading.Lock()

    @property
    def api(self):
        if self._api is None:
            self._api = Win32()
        return self._api

    def _log(self, event: str, **kw) -> None:
        if self.audit is not None:
            try:
                self.audit.log(event, **kw)
            except Exception:  # noqa: BLE001
                pass

    def list(self, with_names: bool = True) -> list[dict]:
        return build(self.api, with_names)

    def report(self) -> str:
        ds = self.list()
        if not ds:
            return "Windows reports no active displays."
        return "\n".join(describe(d) for d in ds)

    def modes_text(self, display: str = "") -> str:
        d = resolve(self.list(False), display)
        ms = self.api.modes(d["device"])
        by_size: dict = {}
        for m in ms:
            by_size.setdefault((m["width"], m["height"]), set()).add(m["hz"])
        rows = sorted(by_size.items(), reverse=True)[:20]
        return f"Modes for display {d['number']} ({d['name']}), now {d['width']}x{d['height']} @ {d['hz']} Hz:\n" + \
            "\n".join(f"  {w}x{h}: {', '.join(str(r) for r in sorted(hz))} Hz" for (w, h), hz in rows)

    # ---- mode change: read -> CDS_TEST -> temporary apply -> read back -> keep or put back
    def change(self, display: str = "", width=None, height=None, hz=None, orientation=None, keep_seconds: float = 20) -> str:
        with self.lock:
            if self.pending:
                raise RuntimeError("another display change is waiting for 'keep it' or 'undo'; answer that first")
        d = resolve(self.list(False), display)
        before = self.api.current_mode(d["device"])
        if not before:
            raise RuntimeError(f"couldn't read the current mode of {d['device']}")
        target = plan_mode(before, self.api.modes(d["device"]), width, height, hz, parse_orientation(orientation))
        if same_mode(before, target):
            return f"Display {d['number']} ({d['name']}) is already {target['width']}x{target['height']} @ {target['hz']} Hz, {ORIENT[target['orientation']]}."
        code = self.api.change(d["device"], target, CDS_TEST)
        if code != 0:
            self._log("display_change", device=d["device"], target=target, ok=False, stage="test", code=code)
            raise RuntimeError(f"Windows' test of that mode failed: {DISP.get(code, code)}. Nothing was changed.")
        code = self.api.change(d["device"], target, 0)                    # dynamic: not written to the registry yet
        after = self.api.current_mode(d["device"])
        if code != 0 or not same_mode(after, target):
            self.api.change(d["device"], before, 0)
            self._log("display_change", device=d["device"], target=target, ok=False, stage="apply", code=code, readback=after)
            raise RuntimeError(f"Windows didn't apply it ({DISP.get(code, code)}; it reads back as "
                               f"{(after or {}).get('width')}x{(after or {}).get('height')} @ {(after or {}).get('hz')} Hz). Put the old mode back.")
        secs = max(8.0, min(float(keep_seconds or 20), 60.0))
        token = {"kind": "mode", "device": d["device"], "number": d["number"], "name": d["name"], "before": before, "target": target,
                 "until": self.clock() + secs}
        t = self.timer(secs, self._expire, args=(token,))
        t.daemon = True
        token["timer"] = t
        with self.lock:
            self.pending = token
        t.start()
        self._log("display_change", device=d["device"], target=target, ok=True, stage="trial", before=before)
        return (f"Display {d['number']} ({d['name']}) is now {target['width']}x{target['height']} @ {target['hz']} Hz, {ORIENT[target['orientation']]} "
                f"(read back from Windows). Say 'keep the display settings' within {int(secs)} seconds or it goes back to "
                f"{before['width']}x{before['height']} @ {before['hz']} Hz, {ORIENT.get(before['orientation'], '?')}.")

    def _restore(self, tok: dict) -> bool:
        if tok["kind"] == "mode":
            self.api.change(tok["device"], tok["before"], 0)
            if not same_mode(self.api.current_mode(tok["device"]), tok["before"]):
                self.api.change(None, None, 0)                            # fall back to what's saved in the registry (the old mode)
            return same_mode(self.api.current_mode(tok["device"]), tok["before"])
        self._apply_primary(tok["before_primary"], tok["before_positions"])
        return self._primary_device() == tok["before_primary"]

    def _expire(self, tok: dict) -> None:
        with self.lock:
            if self.pending is not tok:
                return
            self.pending = None
        ok = self._restore(tok)
        self._log("display_revert", device=tok.get("device") or tok.get("before_primary"), ok=ok, reason="not confirmed in time")

    def confirm(self) -> str:
        with self.lock:
            tok, self.pending = self.pending, None
        if not tok:
            return "There's no display change waiting to be kept."
        tok["timer"].cancel()
        if tok["kind"] == "primary":
            self._log("display_keep", kind="primary", device=tok["device"], ok=True)
            return f"Kept display {tok['number']} ({tok['name']}) as the main display."
        code = self.api.change(tok["device"], tok["target"], CDS_UPDATEREGISTRY)       # now save it so it survives a restart
        after = self.api.current_mode(tok["device"])
        ok = code == 0 and same_mode(after, tok["target"])
        self._log("display_keep", device=tok["device"], target=tok["target"], ok=ok, code=code)
        if not ok:
            return f"It's still applied, but Windows couldn't save it for next time ({DISP.get(code, code)})."
        t = tok["target"]
        return f"Kept: display {tok['number']} stays {t['width']}x{t['height']} @ {t['hz']} Hz, {ORIENT[t['orientation']]} (saved and read back)."

    def undo(self) -> str:
        with self.lock:
            tok, self.pending = self.pending, None
        if not tok:
            return "There's no display change waiting; nothing to undo."
        tok["timer"].cancel()
        ok = self._restore(tok)
        self._log("display_revert", device=tok.get("device"), ok=ok, reason="user undo")
        return "Put the display back the way it was (read back from Windows)." if ok else "I tried to put it back but Windows reads a different mode; open Settings > Display."

    # ---- primary display
    def _primary_device(self) -> str:
        return next((d["device"] for d in self.list(False) if d["primary"]), "")

    def _apply_primary(self, device: str, positions: dict[str, tuple[int, int]]) -> int:
        worst = 0
        for dev, (x, y) in positions.items():
            flags = CDS_UPDATEREGISTRY | CDS_NORESET | (CDS_SET_PRIMARY if dev == device else 0)
            code = self.api.change(dev, {"x": x, "y": y}, flags)
            worst = code if code != 0 else worst
        final = self.api.change(None, None, 0)                            # apply everything queued with CDS_NORESET at once
        return worst or final

    def set_primary(self, display: str, keep_seconds: float = 20) -> str:
        with self.lock:
            if self.pending:
                raise RuntimeError("another display change is waiting for 'keep it' or 'undo'; answer that first")
        ds = self.list(False)
        if len(ds) < 2:
            return "There's only one display, so it's already the main one."
        d = resolve(ds, display)
        if d["primary"]:
            return f"Display {d['number']} ({d['name']}) is already the main display."
        old = next((x for x in ds if x["primary"]), ds[0])
        before_pos = {x["device"]: (x["x"], x["y"]) for x in ds}
        code = self._apply_primary(d["device"], primary_positions(ds, d["device"]))
        now = self._primary_device()
        if now != d["device"]:
            self._apply_primary(old["device"], before_pos)
            self._log("display_primary", device=d["device"], ok=False, code=code)
            raise RuntimeError(f"Windows didn't make it the main display ({DISP.get(code, code)}); nothing changed.")
        secs = max(8.0, min(float(keep_seconds or 20), 60.0))
        tok = {"kind": "primary", "device": d["device"], "number": d["number"], "name": d["name"], "before_primary": old["device"],
               "before_positions": before_pos, "until": self.clock() + secs}
        t = self.timer(secs, self._expire, args=(tok,))
        t.daemon = True
        tok["timer"] = t
        with self.lock:
            self.pending = tok
        t.start()
        self._log("display_primary", device=d["device"], ok=True, before=old["device"], stage="trial")
        return (f"Display {d['number']} ({d['name']}) is now the main display (read back from Windows). Say 'keep the display settings' "
                f"within {int(secs)} seconds or display {old['number']} becomes the main one again.")

    # ---- windows on monitors
    def move_window(self, display: str, title: str = "", position: str = "same") -> str:
        """Move a window (blank title = the one in front) to a display: position same | maximize | left | right | top | bottom | center."""
        from . import desktop_win as dw
        from .control_win import _title_of, snap_geometry
        ds = self.list(False)
        d = resolve(ds, display)
        hwnd = dw._find(title) if str(title or "").strip() else self.api.foreground()
        if not hwnd:
            raise RuntimeError("no window to move")
        src_h = self.api.window_monitor(hwnd)
        src = next((x for x in ds if x.get("hmonitor") == src_h), None)
        state = self.api.window_state(hwnd)
        pos = (position or "same").strip().lower()
        if pos in ("same", "", "keep"):
            rect = target_rect(self.api.window_rect(hwnd), (src or d)["work"], d["work"])
            final = "maximized" if state == "maximized" else "normal"
        elif pos in ("maximize", "maximise", "full", "fullscreen"):
            rect, final = d["work"], "maximized"
        elif pos in ("left", "right", "top", "bottom", "center"):
            rect, final = snap_geometry(pos, d["work"]), "normal"
        else:
            raise ValueError("position is same, maximize, left, right, top, bottom or center")
        self.api.place(hwnd, rect, final)
        landed = self.api.window_monitor(hwnd)
        if d.get("hmonitor") and landed != d["hmonitor"]:
            raise RuntimeError(f"Windows kept the window on another display (asked for display {d['number']})")
        name = _title_of(hwnd)
        return f"Moved {(name or title or 'the window')[:60]} to display {d['number']} ({d['name']}){'' if pos in ('same', '') else ', ' + pos} - checked: it's on that display now."


_SERVICE: Displays | None = None


def service(audit=None) -> Displays:
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = Displays(audit=audit)
    elif audit is not None and _SERVICE.audit is None:
        _SERVICE.audit = audit
    return _SERVICE

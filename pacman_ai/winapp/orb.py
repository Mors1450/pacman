"""Pakman's status orb: a small always-on-top pill in the corner of the screen, there whenever Pakman is running.

It shows, at a glance:
  * a mic light: green = listening for you, red = hearing you now, amber = speaking, grey = mic off
  * what Pakman is doing right now ("Reading classroom.google.com", "Waiting for your OK", "Idle")
  * badges when it is driving the browser, looking at the screen, or the emergency stop is on
  * a square STOP button (emergency stop: cancels what's running and blocks new actions until you resume)
Click anywhere else on it to bring up Pakman.

A plain Win32 window (ctypes + GDI): no taskbar button, never takes your keyboard focus (WS_EX_NOACTIVATE), and never appears
in screenshots Pakman takes of your screen (SetWindowDisplayAffinity: WDA_EXCLUDEFROMCAPTURE, Windows 10 2004+).
`describe()` is pure and tested everywhere; the window itself is tested on Windows CI."""
from __future__ import annotations

import threading

GREEN, RED, AMBER, GREY, CYAN = 0x4CD964, 0xFF453A, 0xFFB020, 0x7A7A85, 0x28E1FF
W, H, MARGIN = 300, 52, 14


def describe(s: dict) -> dict:
    """App state -> what the orb shows. Keys used: estop, listening, hearing, speaking, busy, status, approvals, browser, screen."""
    if s.get("estop"):
        return {"dot": RED, "text": "Stopped (emergency stop on)", "badges": ["STOP"], "stop_label": "resume"}
    if s.get("hearing"):
        dot = RED
    elif s.get("speaking"):
        dot = AMBER
    elif s.get("listening"):
        dot = GREEN
    else:
        dot = GREY
    if s.get("approvals"):
        text = f"Waiting for your OK ({s['approvals']})"
    elif s.get("busy"):
        text = str(s.get("status") or "Working...")
    elif s.get("speaking"):
        text = "Speaking"
    elif s.get("hearing"):
        text = "Hearing you"
    else:
        text = "Listening" if s.get("listening") else "Idle (mic off)"
    badges = [b for b, on in (("WEB", s.get("browser")), ("SCREEN", s.get("screen")), ("AWARE", s.get("aware"))) if on]
    return {"dot": dot, "text": text[:48], "badges": badges, "stop_label": "stop"}


def _rgb(c: int) -> int:                      # 0xRRGGBB -> GDI COLORREF 0x00BBGGRR
    return ((c & 0xFF) << 16) | (c & 0xFF00) | ((c >> 16) & 0xFF)


class Orb:
    """Orb(get_state, on_stop, on_open).start() -> True if the window is up. All Win32 work happens on the orb's own thread."""

    def __init__(self, get_state, on_stop, on_open, refresh_ms: int = 500, visible=lambda: True):
        self.get_state, self.on_stop, self.on_open, self.visible = get_state, on_stop, on_open, visible
        self.shown = True
        self.refresh_ms = refresh_ms
        self.hwnd = None
        self.error = ""
        self._view = describe({})
        self._thread = None
        self._ready = threading.Event()

    # ---- lifecycle
    def start(self, timeout: float = 5.0) -> bool:
        self._thread = threading.Thread(target=self._run, daemon=True, name="pacman-orb")
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self.hwnd)

    def stop(self) -> None:
        if self.hwnd:
            import ctypes
            from ctypes import wintypes
            post = ctypes.WinDLL("user32").PostMessageW
            post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            post(self.hwnd, 0x0010, 0, 0)                                      # WM_CLOSE

    # ---- hit testing (pure)
    @staticmethod
    def stop_rect() -> tuple[int, int, int, int]:
        return (W - 46, 8, W - 10, H - 8)

    def _refresh(self) -> None:
        try:
            self._view = describe(self.get_state() or {})
        except Exception as e:  # noqa: BLE001 - a status hiccup must never kill the orb
            self._view = {"dot": GREY, "text": f"status error: {str(e)[:30]}", "badges": [], "stop_label": "stop"}

    # ---- the window
    def _run(self) -> None:
        try:
            self._create_and_loop()
        except Exception as e:  # noqa: BLE001
            self.error = f"{type(e).__name__}: {e}"
            self._ready.set()

    def _create_and_loop(self) -> None:
        import ctypes
        from ctypes import wintypes
        # private DLL objects: argtypes declared here can't clash with other modules' use of ctypes.windll
        u, g, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32"), ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        for lib, names in ((u, ("BeginPaint", "LoadCursorW", "SetCursor")), (g, ("CreateSolidBrush", "CreateFontW", "SelectObject", "GetStockObject", "CreateRoundRectRgn")),
                           (k, ("GetModuleHandleW",))):
            for name in names:
                getattr(lib, name).restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        u.FillRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT), ctypes.c_void_p]
        u.SetWindowRgn.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
        u.SetCursor.argtypes = [ctypes.c_void_p]
        # Every handle is pointer-sized: without these declarations ctypes squeezed 64-bit HDCs into a C int and painting
        # failed ("int too long to convert", 390 times in one CI-Windows run) - a blank orb on a real PC.
        V, I, H_, D = ctypes.c_void_p, ctypes.c_int, wintypes.HWND, wintypes.DWORD
        for fn, args in ((g.SetBkMode, [V, I]), (g.Ellipse, [V, I, I, I, I]), (g.SetTextColor, [V, D]), (g.GetStockObject, [I]),
                         (g.CreateSolidBrush, [D]), (g.CreateRoundRectRgn, [I, I, I, I, I, I]),
                         (g.CreateFontW, [I, I, I, I, I, D, D, D, D, D, D, D, D, wintypes.LPCWSTR]),
                         (u.DrawTextW, [V, wintypes.LPCWSTR, I, ctypes.POINTER(wintypes.RECT), wintypes.UINT]),
                         (u.InvalidateRect, [H_, V, wintypes.BOOL]), (u.ShowWindow, [H_, I]), (u.KillTimer, [H_, V]),
                         (u.SetTimer, [H_, V, wintypes.UINT, V]), (u.SetLayeredWindowAttributes, [H_, D, ctypes.c_ubyte, D]),
                         (u.SetWindowDisplayAffinity, [H_, D]), (u.LoadCursorW, [V, V]), (u.GetSystemMetrics, [I]),
                         (u.PostQuitMessage, [I]), (u.UnregisterClassW, [wintypes.LPCWSTR, V]), (k.GetModuleHandleW, [wintypes.LPCWSTR])):
            fn.argtypes = args
        u.CreateWindowExW.restype = wintypes.HWND
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                        ("fIncUpdate", wintypes.BOOL), ("rgbReserved", ctypes.c_byte * 32)]

        u.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        u.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        WM_DESTROY, WM_PAINT, WM_TIMER, WM_LBUTTONUP, WM_SETCURSOR = 0x0002, 0x000F, 0x0113, 0x0202, 0x0020
        sr = self.stop_rect()

        def paint(hwnd):
            ps = PAINTSTRUCT()
            hdc = u.BeginPaint(hwnd, ctypes.byref(ps))
            try:
                v = self._view
                bg = g.CreateSolidBrush(_rgb(0x14101F))
                u.FillRect(hdc, ctypes.byref(wintypes.RECT(0, 0, W, H)), bg)
                g.DeleteObject(bg)
                g.SetBkMode(hdc, 1)                                                    # TRANSPARENT
                dot = g.CreateSolidBrush(_rgb(v["dot"]))
                old_brush = g.SelectObject(hdc, dot)
                old_pen = g.SelectObject(hdc, g.GetStockObject(8))                     # NULL_PEN: no outline
                g.Ellipse(hdc, 14, H // 2 - 7, 28, H // 2 + 7)
                g.SelectObject(hdc, old_pen)
                g.SelectObject(hdc, old_brush)
                g.DeleteObject(dot)
                font = g.CreateFontW(-15, 0, 0, 0, 500, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
                oldf = g.SelectObject(hdc, font)
                g.SetTextColor(hdc, _rgb(0xF2F0FA))
                u.DrawTextW(hdc, v["text"], -1, ctypes.byref(wintypes.RECT(38, 6, sr[0] - 6, H // 2 + 8)), 0x20 | 0x4 | 0x8000)   # SINGLELINE|VCENTER|END_ELLIPSIS
                if v["badges"]:
                    g.SetTextColor(hdc, _rgb(CYAN))
                    small = g.CreateFontW(-11, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
                    g.SelectObject(hdc, small)
                    u.DrawTextW(hdc, "  ".join(v["badges"]), -1, ctypes.byref(wintypes.RECT(38, H // 2 + 6, sr[0] - 6, H - 4)), 0x20)
                    g.SelectObject(hdc, font)
                    g.DeleteObject(small)
                g.SelectObject(hdc, oldf)
                g.DeleteObject(font)
                stop = g.CreateSolidBrush(_rgb(RED if v["stop_label"] == "stop" else GREEN))
                u.FillRect(hdc, ctypes.byref(wintypes.RECT(sr[0] + 9, sr[1] + 9, sr[2] - 9, sr[3] - 9)), stop)
                g.DeleteObject(stop)
            finally:
                u.EndPaint(hwnd, ctypes.byref(ps))

        def proc(hwnd, msg, wp, lp):
            if msg == WM_PAINT:
                paint(hwnd)
                return 0
            if msg == WM_TIMER:
                want = bool(self.visible())
                if want != self.shown:                                                 # Settings switch, live
                    u.ShowWindow(hwnd, 4 if want else 0)                               # SW_SHOWNOACTIVATE / SW_HIDE
                    self.shown = want
                if want:
                    self._refresh()
                    u.InvalidateRect(hwnd, None, False)
                return 0
            if msg == WM_LBUTTONUP:
                x, y = lp & 0xFFFF, (lp >> 16) & 0xFFFF
                try:
                    (self.on_stop if sr[0] <= x <= sr[2] and sr[1] <= y <= sr[3] else self.on_open)()
                except Exception:  # noqa: BLE001
                    pass
                self._refresh()
                u.InvalidateRect(hwnd, None, False)
                return 0
            if msg == WM_SETCURSOR:
                u.SetCursor(u.LoadCursorW(None, ctypes.c_void_p(32649)))                                # IDC_HAND
                return 1
            if msg == WM_DESTROY:
                u.KillTimer(hwnd, 1)
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wp, lp)

        self._proc = WNDPROC(proc)                                                     # keep a reference: Windows calls it
        hinst = k.GetModuleHandleW(None)
        # One window class PER orb: a class keeps the window procedure it was registered with, so a shared "PakmanOrb" class
        # sent a restarted orb's clicks and paints to the first (dead) orb object. Unregistered again when the window is gone.
        cls = f"PakmanOrb{id(self):x}"
        wc = WNDCLASSW(0, self._proc, 0, 0, wintypes.HINSTANCE(hinst), None, None, None, None, cls)
        if not u.RegisterClassW(ctypes.byref(wc)):
            self.error = f"RegisterClass failed ({ctypes.get_last_error()})"
            self._ready.set()
            return
        sw = u.GetSystemMetrics(0)
        ex = 0x8 | 0x80 | 0x08000000 | 0x00080000                                       # TOPMOST | TOOLWINDOW | NOACTIVATE | LAYERED
        hwnd = u.CreateWindowExW(ex, cls, "Pakman status", 0x80000000 | 0x10000000, sw - W - MARGIN, MARGIN, W, H,
                                 None, None, wintypes.HINSTANCE(hinst), None)          # WS_POPUP | WS_VISIBLE
        if not hwnd:
            self.error = f"CreateWindowEx failed ({ctypes.get_last_error()})"
            u.UnregisterClassW(cls, wintypes.HINSTANCE(hinst))
            self._ready.set()
            return
        u.SetLayeredWindowAttributes(hwnd, 0, 238, 0x2)                                # LWA_ALPHA: slightly see-through
        try:
            rgn = g.CreateRoundRectRgn(0, 0, W + 1, H + 1, H, H)
            u.SetWindowRgn(hwnd, rgn, True)                                            # pill shape
            u.SetWindowDisplayAffinity(hwnd, 0x11)                                     # WDA_EXCLUDEFROMCAPTURE: not in Pakman's screenshots
        except Exception:  # noqa: BLE001
            pass
        self.hwnd = hwnd
        self._refresh()
        u.SetTimer(hwnd, 1, self.refresh_ms, None)
        self._ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        self.hwnd = None
        u.UnregisterClassW(cls, wintypes.HINSTANCE(hinst))

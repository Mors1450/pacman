"""'Hands off' guard (blueprint 111/122/123): while Pakman is operating the desktop, if YOU touch the keyboard or mouse, Pakman
stops and gives control back instead of fighting you for it.

Windows low-level keyboard and mouse hooks (SetWindowsHookExW WH_KEYBOARD_LL / WH_MOUSE_LL) see every input event together with
an "injected" flag. Pakman's own typing and clicks (SendInput / mouse_event) carry that flag and are ignored; real key presses,
real clicks and a real mouse movement of more than `move_px` pixels count as you taking over.

The hooks only run while a desktop-control session is armed, on one thread with its own message loop, and only look at event
TYPES and the injected flag - which key was pressed is never read, stored or logged (this is not a keylogger). The decision
logic is the pure `Detector`, so it is tested everywhere; the hook thread is Windows-only."""
from __future__ import annotations

import ctypes
import math
import os
import threading
import time

WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
WM_MOUSEMOVE = 0x0200
CLICKS = {0x0201, 0x0204, 0x0207, 0x020A, 0x020B, 0x020E}      # L/R/M button down, wheel, X button down, horizontal wheel
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01


class Detector:
    """Pure: feed events, ask taken()."""

    def __init__(self, move_px: int = 40):
        self.move_px = move_px
        self.reason = ""
        self._origin: tuple[int, int] | None = None

    def reset(self) -> None:
        self.reason, self._origin = "", None

    def key(self, msg: int, flags: int) -> None:
        if msg in (WM_KEYDOWN, WM_SYSKEYDOWN) and not flags & LLKHF_INJECTED and not self.reason:
            self.reason = "you pressed a key"

    def mouse(self, msg: int, x: int, y: int, flags: int) -> None:
        if flags & LLMHF_INJECTED or self.reason:
            return
        if msg in CLICKS:
            self.reason = "you used the mouse"
        elif msg == WM_MOUSEMOVE:
            if self._origin is None:
                self._origin = (x, y)
            elif math.hypot(x - self._origin[0], y - self._origin[1]) > self.move_px:
                self.reason = "you moved the mouse"

    def taken(self) -> str:
        return self.reason


class _KBD(ctypes.Structure):
    _fields_ = [("vkCode", ctypes.c_uint32), ("scanCode", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32),
                ("extra", ctypes.c_size_t)]


class _MS(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("mouseData", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class Guard:
    """arm() at the start of a desktop-control session, disarm() at the end; taken() says whether (and how) you took over."""

    def __init__(self, move_px: int = 40, on_taken=None):
        self.detector = Detector(move_px)
        self.on_taken = on_taken
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self.error = ""
        self.armed_at = 0.0

    def supported(self) -> bool:
        return os.name == "nt"

    def taken(self) -> str:
        return self.detector.taken() if self._thread else ""

    def arm(self) -> bool:
        self.detector.reset()
        self.armed_at = time.time()
        if self._thread and self._thread.is_alive():
            return True
        if not self.supported():
            self.error = "needs Windows"
            return False
        self._ready.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pakman-takeover-guard")
        self._thread.start()
        self._ready.wait(3)
        return not self.error

    def disarm(self) -> None:
        t, self._thread = self._thread, None
        if t and self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)      # WM_QUIT ends the message loop
            t.join(2)
        self._tid = 0

    def _fire(self, before: str) -> None:
        if not before and self.detector.reason and self.on_taken:
            try:
                self.on_taken(self.detector.reason)
            except Exception:  # noqa: BLE001 - never let a listener break input
                pass

    def _loop(self) -> None:
        from ctypes import wintypes
        u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, PROC, wintypes.HINSTANCE, wintypes.DWORD]
        u.SetWindowsHookExW.restype = wintypes.HHOOK
        u.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        u.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        hooks = []

        def on_kbd(code, wp, lp):
            if code >= 0:
                before = self.detector.reason
                self.detector.key(int(wp), ctypes.cast(lp, ctypes.POINTER(_KBD)).contents.flags)
                self._fire(before)
            return u.CallNextHookEx(None, code, wp, lp)

        def on_mouse(code, wp, lp):
            if code >= 0:
                m = ctypes.cast(lp, ctypes.POINTER(_MS)).contents
                before = self.detector.reason
                self.detector.mouse(int(wp), m.x, m.y, m.flags)
                self._fire(before)
            return u.CallNextHookEx(None, code, wp, lp)

        kp, mp = PROC(on_kbd), PROC(on_mouse)                      # keep references alive for the life of the loop
        try:
            self._tid = k.GetCurrentThreadId()
            mod = k.GetModuleHandleW(None)
            for kind, proc in ((13, kp), (14, mp)):                 # WH_KEYBOARD_LL, WH_MOUSE_LL
                h = u.SetWindowsHookExW(kind, proc, mod, 0)
                if not h:
                    self.error = f"Windows refused the input hook (error {ctypes.get_last_error()})"
                    return
                hooks.append(h)
            self._ready.set()
            msg = wintypes.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for h in hooks:
                u.UnhookWindowsHookEx(h)
            self._ready.set()

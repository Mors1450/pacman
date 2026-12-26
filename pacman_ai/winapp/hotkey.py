"""A global hotkey for Windows (default Ctrl+Alt+Space): press it anywhere and Pakman comes up and listens, no wake word needed.
Hold it down instead and it's hold-to-talk (blueprint 64): Pakman listens for as long as the key is held, pauses included, and
takes what you said the moment you let go. Plain ctypes (RegisterHotKey + a message loop in its own thread, GetAsyncKeyState
for the hold): nothing to install. `parse` and HoldWatch are pure and tested everywhere."""
from __future__ import annotations

import threading
import time

MOD = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "super": 0x8}
KEYS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08}
KEYS.update({f"f{i}": 0x6F + i for i in range(1, 25)})
KEYS.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})              # a-z -> the virtual-key codes of A-Z
KEYS.update({str(d): 0x30 + d for d in range(10)})


def parse(combo: str) -> tuple[int, int]:
    """'ctrl+alt+space' -> (modifiers, virtual key). ValueError if it isn't a usable combination (needs at least one modifier)."""
    mods, key = 0, None
    for part in [p.strip().lower() for p in str(combo).replace(" ", "").split("+") if p.strip()]:
        if part in MOD:
            mods |= MOD[part]
        elif part in KEYS and key is None:
            key = KEYS[part]
        else:
            raise ValueError(f"don't know the key '{part}'")
    if key is None or not mods:
        raise ValueError("a hotkey needs at least one modifier (ctrl, alt, shift, win) and one key")
    return mods, key


class HoldWatch:
    """After the hotkey fires: if the key is still down after `hold_after` seconds it's a hold -> on_hold(); when it comes up
    -> on_release(). A quick tap calls neither. `max_hold` ends a hold whose key-up was never seen (a stuck or lost key)."""

    def __init__(self, is_down, on_hold, on_release, hold_after: float = 0.35, poll: float = 0.03, max_hold: float = 60.0,
                 clock=time.monotonic, sleep=time.sleep):
        self.is_down, self.on_hold, self.on_release = is_down, on_hold, on_release
        self.hold_after, self.poll, self.max_hold, self.clock, self.sleep = hold_after, poll, max_hold, clock, sleep

    def run(self) -> str:
        """'tap' or 'hold' (after on_release has been called)."""
        t0 = self.clock()
        while self.clock() - t0 < self.hold_after:
            if not self.is_down():
                return "tap"
            self.sleep(self.poll)
        try:
            self.on_hold()
            while self.is_down() and self.clock() - t0 < self.max_hold:
                self.sleep(self.poll)
        finally:
            self.on_release()
        return "hold"


class Hotkey:
    def __init__(self, combo: str, callback, on_hold=None, on_release=None):
        self.combo, self.callback = combo, callback
        self.on_hold, self.on_release = on_hold, on_release
        self.last = ""                                                             # 'tap' / 'hold' of the latest press
        self._watching = threading.Lock()
        self.ok = False
        self.error = ""
        self._tid = 0
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        import os
        if os.name != "nt":
            self.error = "Windows only"
            return False
        try:
            mods, key = parse(self.combo)
        except ValueError as e:
            self.error = str(e)
            return False
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(mods, key, ready), daemon=True, name="pacman-hotkey")
        self._thread.start()
        ready.wait(3)
        return self.ok

    def _loop(self, mods: int, key: int, ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = k.GetCurrentThreadId()
        if not u.RegisterHotKey(None, 1, mods | 0x4000, key):                     # 0x4000 = don't repeat while held
            self.error = "another program already uses that key combination"
            ready.set()
            return
        self.ok = True
        ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:                                              # WM_HOTKEY
                try:
                    self.callback()
                except Exception:  # noqa: BLE001 - a bug in the callback must not kill the hotkey
                    pass
                if self.on_hold is not None and self._watching.acquire(blocking=False):
                    threading.Thread(target=self._watch, args=(key,), daemon=True, name="pacman-hotkey-hold").start()
        u.UnregisterHotKey(None, 1)

    def _watch(self, key: int) -> None:
        import ctypes
        down = lambda: bool(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000)  # noqa: E731 - the key itself, right now

        def safe(fn):
            def call():
                try:
                    fn()
                except Exception:  # noqa: BLE001 - a bug in the voice side must not leave the watcher stuck
                    pass
            return call
        try:
            self.last = HoldWatch(down, safe(self.on_hold), safe(self.on_release or (lambda: None))).run()
        finally:
            self._watching.release()

    def stop(self) -> None:
        if self._tid:
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)      # WM_QUIT
            except Exception:  # noqa: BLE001
                pass

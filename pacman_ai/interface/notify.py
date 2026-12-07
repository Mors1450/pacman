"""Desktop notifications (notify-send) with a terminal-bell fallback and simple rate limiting."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

from ..computer.apps import _gui_env


class Notifier:
    def __init__(self, bus=None, min_interval: float = 0.5, cfg=None):
        self.bus, self.min_interval, self.cfg = bus, min_interval, cfg
        self._last = 0.0
        self._lock = threading.Lock()

    def __call__(self, title: str, message: str, urgency: str = "normal") -> None:
        self.send(title, message, urgency)

    def send(self, title: str, message: str, urgency: str = "normal") -> None:
        if self.cfg is not None and not self.cfg.get("notify.enabled", True) and urgency != "critical":
            return                                          # you turned notifications off (critical ones still come through)
        with self._lock:
            if time.time() - self._last < self.min_interval:
                return
            self._last = time.time()
        if self.bus:
            self.bus.publish("notify", title=title, message=message)
        if shutil.which("notify-send") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            try:
                subprocess.Popen(["notify-send", "-a", "Pakman", "-u", urgency, "-i", "dialog-information", title, message[:300]],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_gui_env(), start_new_session=True)
            except OSError:
                pass

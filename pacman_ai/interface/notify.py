"""Notifications: published on the event bus, where the Windows app shows them as Windows notifications (tray). Rate limited."""
from __future__ import annotations

import threading
import time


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

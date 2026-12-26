"""Automation engine: one thread that ticks the scheduler every second and polls event triggers."""
from __future__ import annotations

import threading
import time

from ..util import try_lock


class AutomationEngine:
    def __init__(self, cfg, scheduler, triggers, get_sample, guardian, audit):
        self.cfg, self.scheduler, self.triggers, self.get_sample = cfg, scheduler, triggers, get_sample
        self.guardian, self.audit = guardian, audit
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_poll = 0.0
        self._busy_since: float | None = None            # when the current pass started (the watchdog spots a stuck one)

    def _loop(self) -> None:
        tick = float(self.cfg.get("automation.tick", 1.0))
        poll = float(self.cfg.get("automation.trigger_poll", 5.0))
        while not self._stop.is_set():
            self._busy_since = time.time()
            try:
                if not self.guardian.estopped:               # automation pauses during an emergency stop
                    self.scheduler.tick()
                    if time.time() - self._last_poll >= poll:
                        self._last_poll = time.time()
                        self.triggers.poll(self.get_sample())
            except Exception as e:  # noqa: BLE001
                self.audit.log("automation_error", error=f"{type(e).__name__}: {e}")
            self._busy_since = None
            self._stop.wait(tick)

    def start(self) -> bool:
        """Returns False if another Pakman process (e.g. the daemon) already runs the automation."""
        if self._thread and self._thread.is_alive():
            return True
        if getattr(self, "_lock", None) is None:          # a watchdog restart keeps the lock this process already holds
            self._lock = try_lock("automation")
        if self._lock is None:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="automation", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

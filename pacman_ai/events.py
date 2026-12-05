"""Tiny in-process pub/sub bus. The dashboard, notifications and logs all listen here."""
from __future__ import annotations

import threading
import time
from collections import deque


class EventBus:
    def __init__(self, keep: int = 1000):
        self._subs: list = []
        self._lock = threading.Lock()
        self.ring: deque = deque(maxlen=keep)

    def subscribe(self, fn) -> None:
        with self._lock:
            self._subs.append(fn)

    def publish(self, event: str, /, **data) -> dict:
        ev = {"ts": time.time(), **data, "kind": event}
        self.ring.append(ev)
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(ev)
            except Exception:  # a broken listener must never break the publisher
                pass
        return ev

    def recent(self, n: int = 50, kinds: tuple | None = None) -> list[dict]:
        evs = [e for e in self.ring if not kinds or e["kind"] in kinds]
        return evs[-n:]

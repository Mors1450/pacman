"""Live task board: every request PacMan works on is a Task the dashboard can show, cancel or review."""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field


@dataclass
class Task:
    id: int
    title: str
    source: str
    status: str = "running"            # running | waiting | done | failed | cancelled
    started: float = field(default_factory=time.time)
    ended: float | None = None
    steps: list[str] = field(default_factory=list)
    result: str = ""
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def elapsed(self) -> float:
        return (self.ended or time.time()) - self.started


class TaskBoard:
    def __init__(self, bus, keep: int = 60):
        self.bus, self.keep = bus, keep
        self._ids = itertools.count(1)
        self._tasks: dict[int, Task] = {}
        self._lock = threading.Lock()

    def create(self, title: str, source: str = "user") -> Task:
        t = Task(next(self._ids), title.strip()[:100], source)
        with self._lock:
            self._tasks[t.id] = t
            for old in sorted(self._tasks)[:-self.keep]:
                if self._tasks[old].status != "running":
                    del self._tasks[old]
        self.bus.publish("task", task_id=t.id, status=t.status, title=t.title)
        return t

    def drop(self, task_id: int) -> None:
        """Chit-chat ('hello') is not a task: take it off the board without a trace."""
        with self._lock:
            self._tasks.pop(task_id, None)

    def step(self, task_id: int, text: str) -> None:
        t = self._tasks.get(task_id)
        if t:
            t.steps.append(text)
            t.steps[:] = t.steps[-30:]
            self.bus.publish("task_step", task_id=task_id, text=text)

    def set_status(self, task_id: int, status: str) -> None:
        t = self._tasks.get(task_id)
        if t and t.status in ("running", "waiting"):
            t.status = status

    def finish(self, task_id: int, status: str, result: str = "") -> None:
        t = self._tasks.get(task_id)
        if t:
            t.status, t.result, t.ended = status, result[:2000], time.time()
            self.bus.publish("task", task_id=task_id, status=status, title=t.title)

    def cancel(self, task_id: int) -> bool:
        t = self._tasks.get(task_id)
        if t and t.status in ("running", "waiting"):
            t.cancel.set()
            return True
        return False

    def cancel_all(self) -> int:
        n = 0
        for t in list(self._tasks.values()):
            if t.status in ("running", "waiting"):
                t.cancel.set()
                n += 1
        return n

    def cancelled(self, task_id: int) -> bool:
        t = self._tasks.get(task_id)
        return bool(t and t.cancel.is_set())

    def get(self, task_id: int) -> Task | None:
        return self._tasks.get(task_id)

    def active(self) -> list[Task]:
        return [t for t in self._tasks.values() if t.status in ("running", "waiting")]

    def recent(self, n: int = 12) -> list[Task]:
        return sorted(self._tasks.values(), key=lambda t: -t.id)[:n]

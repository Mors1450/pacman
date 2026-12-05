"""Tracks every child process PacMan starts so the emergency stop can kill them all."""
from __future__ import annotations

import os
import signal
import subprocess
import threading


class ProcessTracker:
    def __init__(self):
        self._procs: dict[int, subprocess.Popen] = {}
        self._lock = threading.Lock()

    def track(self, proc: subprocess.Popen) -> subprocess.Popen:
        with self._lock:
            self._procs[proc.pid] = proc
        return proc

    def untrack(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs.pop(proc.pid, None)

    def alive(self) -> list[int]:
        with self._lock:
            return [pid for pid, p in self._procs.items() if p.poll() is None]

    def kill_all(self) -> int:
        with self._lock:
            procs = list(self._procs.values())
            self._procs.clear()
        killed = 0
        for p in procs:
            if p.poll() is None:
                from ..compat import kill_tree
                kill_tree(p)                                    # children are started in their own session / process group
                killed += 1
        return killed

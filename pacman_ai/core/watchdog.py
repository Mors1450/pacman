"""Watchdog for Pakman's own background workers (blueprint 578): if a long-running worker thread dies (an unexpected crash
inside it), restart it and tell you - instead of Pakman silently losing its scheduler, security monitor or event delivery.

Each watched worker is (name, expected() -> should it be running?, alive() -> is it?, restart()). A worker that was stopped on
purpose (expected() is False) is left alone. Restarts are limited (max_restarts per hour per worker); past that the watchdog
gives up on it, raises an alert and audits it, so a worker that crashes on start can't loop. It never touches user programs."""
from __future__ import annotations

import threading
import time


class Watchdog:
    def __init__(self, audit=None, alert=None, every: float = 30.0, max_restarts: int = 3, now=time.time):
        self.audit, self.alert, self.every, self.max_restarts, self.now = audit, alert, every, max_restarts, now
        self.workers: dict[str, tuple] = {}
        self.restarts: dict[str, list[float]] = {}
        self.gave_up: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def watch(self, name: str, expected, alive, restart) -> None:
        self.workers[name] = (expected, alive, restart)

    def check(self) -> list[str]:
        """One pass. Returns what it did, e.g. ['restarted automation']."""
        did = []
        now = self.now()
        for name, (expected, alive, restart) in list(self.workers.items()):
            try:
                if not expected() or alive():
                    continue
            except Exception:  # noqa: BLE001 - a broken probe is treated as "can't tell": leave it alone
                continue
            recent = [t for t in self.restarts.get(name, []) if now - t < 3600]
            if len(recent) >= self.max_restarts:
                if name not in self.gave_up:
                    self.gave_up.add(name)
                    self._log("watchdog_gave_up", name)
                    if self.alert:
                        self.alert("high", "pacman", f"Pakman's '{name}' worker keeps crashing; restart Pakman or send a bug report.",
                                   f"watchdog:{name}")
                    did.append(f"gave up on {name}")
                continue
            try:
                restart()
                ok = alive()
            except Exception as e:  # noqa: BLE001
                ok = False
                self._log("watchdog_restart_failed", name, error=f"{type(e).__name__}: {e}"[:200])
            recent.append(now)
            self.restarts[name] = recent
            self._log("watchdog_restarted", name, ok=ok)
            did.append(f"restarted {name}" if ok else f"couldn't restart {name}")
        return did

    def _log(self, kind: str, name: str, **kw) -> None:
        if self.audit:
            self.audit.log(kind, worker=name, **kw)

    def status(self) -> list[dict]:
        out = []
        for name, (expected, alive, _r) in self.workers.items():
            try:
                state = "running" if alive() else ("stopped on purpose" if not expected() else "DOWN")
            except Exception:  # noqa: BLE001
                state = "unknown"
            out.append({"worker": name, "state": "gave up (keeps crashing)" if name in self.gave_up else state,
                        "restarts_last_hour": len([t for t in self.restarts.get(name, []) if self.now() - t < 3600])})
        return out

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.wait(self.every):
                try:
                    self.check()
                except Exception:  # noqa: BLE001 - the watchdog itself must never die
                    pass
        self._thread = threading.Thread(target=loop, name="pakman-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def attach(app) -> Watchdog:
    """Watch the workers start_services() starts. 'expected' = started and not stopped on purpose."""
    wd = Watchdog(app.audit, getattr(app.security, "raise_alert", None))
    t = lambda obj, attr: getattr(obj, attr, None)  # noqa: E731
    wd.watch("security monitor", lambda: not app.security._stop.is_set() and t(app.security, "_thread") is not None,
             lambda: bool(t(app.security, "_thread") and app.security._thread.is_alive()), app.security.start)
    wd.watch("automation", lambda: not app.automation._stop.is_set() and t(app.automation, "_thread") is not None,
             lambda: bool(t(app.automation, "_thread") and app.automation._thread.is_alive()), app.automation.start)
    wd.watch("event delivery", lambda: bool(getattr(app.events, "_started", False)),
             lambda: bool(t(app.events, "_worker") and app.events._worker.is_alive()), app.events.start)
    return wd

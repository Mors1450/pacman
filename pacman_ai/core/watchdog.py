"""Watchdog for Pakman's own background workers (blueprint 578): if a long-running worker thread dies (an unexpected crash
inside it), restart it and tell you - instead of Pakman silently losing its scheduler, security monitor or event delivery.

Each watched worker is (name, expected() -> should it be running?, alive() -> is it?, restart()). A worker that was stopped on
purpose (expected() is False) is left alone. Restarts are limited (max_restarts per hour per worker); past that the watchdog
gives up on it, raises an alert and audits it, so a worker that crashes on start can't loop. It never touches user programs.

A worker can also be alive but stuck (blueprint 573): each worker records when its current pass started (busy_since) and clears it
when the pass ends. A pass running longer than stuck_after seconds is reported once as stuck, with the file:line it is sitting
on (no variable values). The watchdog does NOT start a second copy: Python can't stop the stuck thread, and two copies could
repeat a scheduled job or an event delivery when the first one wakes up. It tells you and leaves restarting Pakman to you."""
from __future__ import annotations

import os
import sys
import sysconfig
import threading
import time


class Watchdog:
    def __init__(self, audit=None, alert=None, every: float = 30.0, max_restarts: int = 3, now=time.time,
                 stuck_after: float = 600.0):
        self.audit, self.alert, self.every, self.max_restarts, self.now = audit, alert, every, max_restarts, now
        self.stuck_after = stuck_after
        self.workers: dict[str, tuple] = {}
        self.busy: dict[str, tuple] = {}                 # name -> (busy_since(), thread())
        self.stuck: dict[str, float] = {}                # name -> busy_since of the pass already reported
        self.restarts: dict[str, list[float]] = {}
        self.gave_up: set[str] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def watch(self, name: str, expected, alive, restart, busy_since=None, thread=None) -> None:
        self.workers[name] = (expected, alive, restart)
        if busy_since is not None:
            self.busy[name] = (busy_since, thread or (lambda: None))

    def _stuck_for(self, name: str, now: float) -> tuple[float, float] | None:
        """(busy_since, seconds) when the worker's current pass has run longer than stuck_after, else None."""
        probe = self.busy.get(name)
        if not probe:
            return None
        try:
            since = probe[0]()
        except Exception:  # noqa: BLE001 - can't tell
            return None
        if not since or now - since < self.stuck_after:
            return None
        return since, now - since

    @staticmethod
    def where(thread) -> str:
        """file:line the thread is executing now: the innermost frame outside Python's own library (and, if that isn't
        Pakman code, the Pakman frame that called it). Names and line numbers only - no values, no locals."""
        if thread is None or thread.ident is None:
            return ""
        frame = sys._current_frames().get(thread.ident)
        stdlib = tuple(os.path.normcase(os.path.realpath(p)) + os.sep for p in
                       {sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["platstdlib"]})
        first, own = "", ""
        while frame is not None and not own:
            code = frame.f_code
            path = os.path.normcase(os.path.realpath(code.co_filename))
            spot = f"{os.path.basename(code.co_filename)}:{frame.f_lineno} in {code.co_name}"
            library = path.startswith(stdlib) and "site-packages" not in path
            if not library and not first:
                first = spot
            if f"{os.sep}pacman_ai{os.sep}" in path:
                own = spot
            frame = frame.f_back
        if first and own and first != own:
            return f"{first}, called from {own}"
        return first or own

    def _check_stuck(self, name: str, now: float, did: list) -> None:
        hit = self._stuck_for(name, now)
        if hit is None:
            self.stuck.pop(name, None)
            return
        since, secs = hit
        if self.stuck.get(name) == since:
            return                                        # this pass was already reported
        self.stuck[name] = since
        try:
            spot = self.where(self.busy[name][1]())
        except Exception:  # noqa: BLE001
            spot = ""
        self._log("watchdog_stuck", name, seconds=int(secs), at=spot)
        if self.alert:
            self.alert("high", "pacman", f"Pakman's '{name}' worker has been stuck on one pass for {int(secs // 60)} min"
                       + (f" (at {spot})" if spot else "") + ". It was not restarted twice over; restart Pakman or send a bug report.",
                       f"watchdog-stuck:{name}")
        did.append(f"{name} stuck")

    def check(self) -> list[str]:
        """One pass. Returns what it did, e.g. ['restarted automation']."""
        did = []
        now = self.now()
        for name, (expected, alive, restart) in list(self.workers.items()):
            try:
                if not expected():
                    continue
                if alive():
                    self._check_stuck(name, now, did)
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
                hit = self._stuck_for(name, self.now()) if state == "running" else None
                if hit:
                    state = f"STUCK for {int(hit[1])} s on one pass"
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
    try:
        stuck_after = max(30.0, float(app.cfg.get("watchdog.stuck_after", 600)))
    except (TypeError, ValueError):
        stuck_after = 600.0
    wd = Watchdog(app.audit, getattr(app.security, "raise_alert", None), stuck_after=stuck_after)
    t = lambda obj, attr: getattr(obj, attr, None)  # noqa: E731
    wd.watch("security monitor", lambda: not app.security._stop.is_set() and t(app.security, "_thread") is not None,
             lambda: bool(t(app.security, "_thread") and app.security._thread.is_alive()), app.security.start,
             lambda: t(app.security, "_busy_since"), lambda: t(app.security, "_thread"))
    wd.watch("automation", lambda: not app.automation._stop.is_set() and t(app.automation, "_thread") is not None,
             lambda: bool(t(app.automation, "_thread") and app.automation._thread.is_alive()), app.automation.start,
             lambda: t(app.automation, "_busy_since"), lambda: t(app.automation, "_thread"))
    wd.watch("event delivery", lambda: bool(getattr(app.events, "_started", False)),
             lambda: bool(t(app.events, "_worker") and app.events._worker.is_alive()), app.events.start,
             lambda: t(app.events, "_busy_since"), lambda: t(app.events, "_worker"))
    return wd

"""Background worker: approved jobs keep running after you quit Pakman (blueprint 197).

`Pakman.exe --pm-worker` (or `python -m pacman_ai.winapp.launcher --pm-worker`) is a headless Pakman with no window, voice,
web page, hotkey or tray. It runs ONLY work you already set up: jobs queued in the background queue and your own scheduled
jobs (reminders, scheduled prompts and commands). It is started on quit only when `app.worker_after_quit` is on (off by
default; Settings) and something is actually due within `app.worker_horizon_minutes`.
* Nothing can be approved here: any action that needs your approval is refused, and the job says so.
* Opening Pakman takes over: the app writes `worker.stop`, the worker finishes its current check and exits.
* It exits by itself when nothing is due, on Emergency Stop, or after `app.worker_max_hours` (12 by default).
* One worker at a time (`worker.lock`); its state is in `worker.json` and every start/stop is in the audit log.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

USER_KINDS = ("prompt", "command", "reminder")


def due_soon(db, now: float, horizon_s: float) -> list[dict]:
    """Your own enabled scheduled jobs due within the horizon, plus never-started queued background jobs."""
    out = []
    try:
        q = ",".join("?" * len(USER_KINDS))
        out += [dict(r, source="schedule") for r in db.query(
            f"SELECT id, name, kind, next_run FROM jobs WHERE enabled=1 AND kind IN ({q}) AND next_run<=? ORDER BY next_run",
            (*USER_KINDS, now + horizon_s))]
    except Exception:  # noqa: BLE001 - table not created yet
        pass
    try:
        out += [dict(r, source="queue") for r in db.query("SELECT id, prompt AS name, status FROM background_jobs WHERE status='queued'")]
    except Exception:  # noqa: BLE001
        pass
    return out


def _busy(app) -> bool:
    try:
        return any(j.get("status") in ("queued", "running") for j in app.background.jobs.values())
    except Exception:  # noqa: BLE001
        return False


class Worker:
    def __init__(self, home: Path, factory, lock=None, clock=time.time, sleep=time.sleep, poll: float = 5.0):
        self.home, self.factory, self.clock, self.sleep, self.poll = Path(home), factory, clock, sleep, poll
        self.lock = lock or _lock_file

    def _state(self, **kw) -> None:
        try:
            (self.home / "worker.json").write_text(json.dumps({"pid": os.getpid(), **kw}), encoding="utf-8")
        except OSError:
            pass

    def run(self) -> str:
        held = self.lock(self.home / "worker.lock")
        if held is None:
            return "another worker is already running"
        stop_file = self.home / "worker.stop"
        try:
            stop_file.unlink()
        except OSError:
            pass
        app = self.factory()
        started = self.clock()
        max_s = float(app.cfg.get("app.worker_max_hours", 12) or 12) * 3600
        horizon = float(app.cfg.get("app.worker_horizon_minutes", 120) or 120) * 60
        app.audit.log("worker_started", pid=os.getpid(), due=len(due_soon(app.db, started, horizon)))
        self._state(started=started, status="running")
        reason = ""
        try:
            start_jobs(app)
            while not reason:
                now = self.clock()
                if stop_file.exists():
                    reason = "Pakman was opened and took over"
                elif app.guardian.estopped:
                    reason = "Emergency Stop"
                elif now - started > max_s:
                    reason = f"the {max_s / 3600:g}-hour limit"
                elif not due_soon(app.db, now, horizon) and not _busy(app):
                    reason = "nothing left to do"
                else:
                    self.sleep(self.poll)
        finally:
            stop_jobs(app)
            app.audit.log("worker_stopped", reason=reason or "error", minutes=round((self.clock() - started) / 60, 1))
            self._state(started=started, status="stopped", reason=reason or "error", ended=self.clock())
            try:
                held.close()
            except Exception:  # noqa: BLE001
                pass
        return reason


def _lock_file(path: Path):
    from ..compat import try_lock_file
    return try_lock_file(path)


def start_jobs(app) -> None:
    """Only what runs your jobs: the scheduler loop (it holds the cross-process 'automation' lock, so the app and a worker
    can never both run it), the event watchers, and never-started queued jobs. No security monitor UI, voice, phone bridge,
    Wi-Fi companion or API socket."""
    for _ in range(40):                                   # the app that spawned us may still be shutting down
        if app.automation.start():
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("another Pakman process is running the scheduler")
    app.events.start()
    app.background.resume_queued()


def stop_jobs(app) -> None:
    for step in (app.automation.stop, app.events.stop):
        try:
            step()
        except Exception:  # noqa: BLE001
            pass


def refuse_approvals(app) -> None:
    """No one is at the PC: every approval request is refused at once (and audited), never left waiting."""
    def deny(req) -> bool:
        app.audit.log("worker_approval_refused", tool=getattr(req, "tool", ""), summary=str(getattr(req, "summary", ""))[:120])
        return False
    app.broker.request = deny


def make_headless_app():
    from ..cli import make_app
    app = make_app(prompt_vault=False)
    refuse_approvals(app)
    return app


def should_start(app, now: float | None = None) -> bool:
    if not app.cfg.get("app.worker_after_quit", False):
        return False
    horizon = float(app.cfg.get("app.worker_horizon_minutes", 120) or 120) * 60
    return bool(due_soon(app.db, now or time.time(), horizon)) or _busy(app)


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--pm-worker"]
    return [sys.executable, "-m", "pacman_ai.winapp.launcher", "--pm-worker"]


def spawn(popen=subprocess.Popen) -> int:
    flags = 0
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= getattr(subprocess, name, 0)
    p = popen(command(), creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL)
    return int(getattr(p, "pid", 0) or 0)


def hand_over(home: Path, lock=None, wait: float = 10.0, sleep=time.sleep) -> bool:
    """Called when Pakman opens: ask a running worker to stop and wait for it. True when no worker is left."""
    lock = lock or _lock_file
    held = lock(home / "worker.lock")
    if held is not None:
        held.close()
        return True
    try:
        (home / "worker.stop").write_text(str(time.time()), encoding="utf-8")
    except OSError:
        return False
    end = time.time() + wait
    while time.time() < end:
        sleep(0.5)
        held = lock(home / "worker.lock")
        if held is not None:
            held.close()
            return True
    return False


def status(home: Path) -> dict:
    try:
        return json.loads((home / "worker.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main() -> int:
    from .. import paths
    reason = Worker(paths.home(), make_headless_app).run()
    return 0 if reason else 1

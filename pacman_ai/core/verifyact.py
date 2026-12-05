"""Verify, don't assume: after an action PacMan checks the world to see that it really happened.

"Opened the app" is only true if a process appears; "saved the file" only if it's on disk with the text in it. Each check is read-only
and quick. If one fails, the failure is appended to the tool's result so the model (or you) sees it and tries something else, instead of
reporting success. Tools without a check are left alone - no check is not the same as a pass."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time


class Verifier:
    def __init__(self, sleep=time.sleep, run=subprocess.run, which=shutil.which):
        self.sleep, self.run, self.which = sleep, run, which
        self.checks = {
            "fs.write": self._file_written, "fs.append": self._file_written, "fs.delete": self._file_gone,
            "app.open": self._app_running, "media.control": self._media, "fs.mkdir": self._dir_made,
        }
        self.reminders = None            # set by the app: callable() -> text of reminder.list
        self.notes = None                # set by the app: callable(text) -> bool

    def check(self, tool: str, args: dict, output: str) -> tuple[bool, str] | None:
        """(True, note) / (False, why) / None when there is no check for this tool."""
        fn = self.checks.get(tool)
        if tool == "reminder.add" and self.reminders:
            fn = self._reminder
        if tool == "note.add" and self.notes:
            fn = self._note
        if not fn:
            return None
        try:
            return fn(args or {}, output or "")
        except Exception:  # noqa: BLE001 - a broken check must never break the action
            return None

    @staticmethod
    def _path(args):
        p = args.get("path")
        return os.path.expanduser(str(p)) if p else None

    def _file_written(self, a, out):
        p = self._path(a)
        if not p:
            return None
        if not os.path.isfile(p):
            return False, f"{p} isn't on disk"
        want = str(a.get("content", ""))
        if want and len(want) < 2_000_000:
            try:
                have = open(p, encoding="utf-8", errors="replace").read()
            except OSError as e:
                return False, f"can't read {p} back: {e}"
            probe = want.strip()[:60]
            if probe and probe not in have:
                return False, f"{p} exists but doesn't contain what was written"
        return True, f"{p} is on disk"

    def _file_gone(self, a, out):
        p = self._path(a)
        if not p:
            return None
        return (not os.path.exists(p)), (f"{p} is gone" if not os.path.exists(p) else f"{p} is still there")

    def _dir_made(self, a, out):
        p = self._path(a)
        return None if not p else (os.path.isdir(p), f"{p} " + ("exists" if os.path.isdir(p) else "wasn't created"))

    def _app_running(self, a, out):
        name = str(a.get("name", "")).strip().lower()
        if not name or not self.which("pgrep") or not re.fullmatch(r"[\w .+-]{1,40}", name):
            return None
        word = name.split()[0]
        for _ in range(6):                                  # apps take a moment to appear
            r = self.run(["pgrep", "-fi", word], capture_output=True, text=True, timeout=5)
            lines = [x for x in r.stdout.split() if x.isdigit() and int(x) != os.getpid()]
            if lines:
                return True, f"{word} is running"
            self.sleep(0.5)
        return False, f"I started {word} but no {word} process showed up"

    def _media(self, a, out):
        want = {"play": "Playing", "resume": "Playing", "pause": "Paused", "stop": "Stopped"}.get(str(a.get("action", "")).lower())
        if not want or not self.which("playerctl"):
            return None
        self.sleep(0.4)
        r = self.run(["playerctl", "status"], capture_output=True, text=True, timeout=5)
        got = r.stdout.strip()
        if not got:
            return None
        ok = got == want or (want == "Stopped" and got in ("Stopped", "Paused"))
        return ok, f"player is {got}"

    def _reminder(self, a, out):
        m = re.search(r"Reminder #(\d+)", out)
        if not m:
            return None
        return (f"#{m.group(1)}" in (self.reminders() or "")), f"reminder #{m.group(1)} " + ("is scheduled" if f"#{m.group(1)}" in (self.reminders() or "") else "isn't in the list")

    def _note(self, a, out):
        return (bool(self.notes(str(a.get("text", "")))), "note saved")

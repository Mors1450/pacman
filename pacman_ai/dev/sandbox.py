"""Sandbox for running untrusted or experimental code on Windows.

Every run happens in a fresh scratch folder, with a cleaned environment (no API keys/tokens), a time limit, and inside a Windows Job
Object (winapp/jobobject.py): memory cap, process-count cap, no clipboard/desktop/shutdown/system-settings access, and every leftover
process is ended when the run finishes. It does NOT isolate files or the network, so running code always asks you first.
"""
from __future__ import annotations

from ..compat import python_cmd

import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..compat import child_flags, kill_tree


@dataclass
class RunResult:
    rc: int
    stdout: str
    stderr: str
    timed_out: bool
    mode: str
    secs: float

    @property
    def ok(self) -> bool:
        return self.rc == 0 and not self.timed_out

    def text(self, limit: int = 5000) -> str:
        out = self.stdout.strip()
        err = self.stderr.strip()
        parts = []
        if out:
            parts.append(out[-limit:])
        if err:
            parts.append("[stderr]\n" + err[-limit:])
        if self.timed_out:
            parts.append(f"[timed out after {self.secs:.0f}s and was killed]")
        parts.append(f"[exit {self.rc} | sandbox: {self.mode}]")
        return "\n".join(parts)


def _job(mem_mb):
    from ..winapp.jobobject import Job
    return Job(mem_mb=mem_mb, max_processes=16)


class Sandbox:
    def __init__(self, tracker=None):
        self.tracker = tracker
        self.mode = "windows-job"

    def describe(self) -> str:
        return ("Windows job object: memory and process caps, no clipboard/desktop/shutdown access, leftovers ended when done. "
                "No file or network isolation, the code runs as you, so it always asks first")

    def run(self, argv: list[str], timeout: float = 20, network: bool = False, mem_mb: int | None = 1024,
            ro: list[str] | None = None, rw: list[str] | None = None, env: dict | None = None,
            cwd: Path | None = None) -> RunResult:
        timeout = max(1.0, min(float(timeout), 300.0))
        work = Path(cwd) if cwd else paths.sub("sandbox") / uuid.uuid4().hex[:10]
        work.mkdir(parents=True, exist_ok=True)
        base_env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "PATHEXT", "COMSPEC", "WINDIR", "APPDATA", "LOCALAPPDATA")}
        base_env.update({"HOME": str(work), "USERPROFILE": str(work), "TEMP": str(work), "TMP": str(work), "PYTHONDONTWRITEBYTECODE": "1"})
        base_env.update(env or {})
        cmd = list(argv)
        t0 = time.time()
        job = _job(mem_mb)
        try:
            proc = subprocess.Popen(cmd, cwd=str(work), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, errors="replace", **child_flags(), env=base_env)
        except OSError:
            job.close()
            raise
        try:
            job.add(proc)                                   # before it can do much; anything it starts later is in the job too
        except OSError as e:                                # never run unconfined: stop it and say why
            kill_tree(proc)
            proc.communicate()
            job.close()
            if cwd is None:
                shutil.rmtree(work, ignore_errors=True)
            return RunResult(-1, "", f"Windows refused to put the code in a job object ({e}); not run unconfined", False, self.mode, 0.0)
        if self.tracker:
            self.tracker.track(proc)
        timed_out = False
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
            out, err = proc.communicate()
        finally:
            job.close()                                     # kill-on-close: grandchildren it left behind are ended too
            if self.tracker:
                self.tracker.untrack(proc)
            if cwd is None:
                shutil.rmtree(work, ignore_errors=True)
        return RunResult(proc.returncode if proc.returncode is not None else -9, out or "", err or "", timed_out,
                         self.mode, time.time() - t0)

    def run_code(self, lang: str, code: str, timeout: float = 20, network: bool = False) -> RunResult:
        runners = {"python": ("main.py", [python_cmd(), "main.py"]), "py": ("main.py", [python_cmd(), "main.py"]),
                   "powershell": ("main.ps1", ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "main.ps1"]), "ps1": ("main.ps1", ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "main.ps1"]),
                   "node": ("main.js", ["node", "main.js"]), "javascript": ("main.js", ["node", "main.js"])}
        if lang.lower() not in runners:
            raise ValueError(f"unsupported language '{lang}' (use python, powershell or node)")
        fname, argv = runners[lang.lower()]
        work = paths.sub("sandbox") / uuid.uuid4().hex[:10]
        work.mkdir(parents=True, exist_ok=True)
        (work / fname).write_text(code, encoding="utf-8")
        try:
            return self.run(argv, timeout=timeout, network=network, cwd=work, mem_mb=None if "node" in argv[0] else 1024)
        finally:
            shutil.rmtree(work, ignore_errors=True)

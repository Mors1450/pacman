"""Terminal control: runs shell commands as child processes in their own session so the emergency stop can
kill them. API keys and other secrets are stripped from the environment the command sees."""
from __future__ import annotations

import os
import re
import signal
import subprocess

from ..compat import child_flags, kill_tree
from ..util import truncate
from ..paths import expand as _expand

_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE)", re.I)


def shell_argv(command: str) -> list[str]:
    """Windows PowerShell (no profile, no prompts)."""
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]


def clean_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    if "GIT_CONFIG_COUNT" in env and any(k.startswith("GIT_CONFIG_KEY_") for k in os.environ) \
            and not any(k.startswith("GIT_CONFIG_KEY_") for k in env):
        # GIT_CONFIG_KEY_n looks like a secret name and was dropped: drop the rest of that set too, or git refuses to run
        for k in [k for k in env if k == "GIT_CONFIG_COUNT" or k.startswith("GIT_CONFIG_VALUE_")]:
            env.pop(k)
    env["TERM"] = env.get("TERM", "dumb")
    env["PACMAN_CHILD"] = "1"
    if extra:
        env.update(extra)
    return env


class Terminal:
    def __init__(self, tracker):
        self.tracker = tracker

    def run(self, command: str, cwd: str | None = None, timeout: float = 30, max_chars: int = 6000) -> tuple[bool, str]:
        timeout = max(1.0, min(float(timeout or 30), 600.0))
        cwd = _expand(cwd) if cwd else os.getcwd()
        if not os.path.isdir(cwd):
            return False, f"working directory does not exist: {cwd}"
        proc = subprocess.Popen(shell_argv(command), cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", env=clean_env(), **child_flags())
        self.tracker.track(proc)
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(proc)
            out, _ = proc.communicate()
        finally:
            self.tracker.untrack(proc)
        out = truncate((out or "").rstrip(), max_chars)
        if timed_out:
            return False, f"{out}\n[timed out after {timeout:.0f}s and was killed]"
        if proc.returncode < 0:
            return False, f"{out}\n[killed by signal {-proc.returncode}]"
        return proc.returncode == 0, f"{out}\n[exit {proc.returncode}]".lstrip()

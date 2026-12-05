"""Sandbox for running untrusted or experimental code. Picks the strongest isolation available:

  bwrap     bubblewrap: read-only system, hidden /home, no network, private PID/IPC (strong)
  firejail  similar, if installed
  unshare   user+network+pid namespaces only: no network, but the filesystem is NOT isolated (partial)
  rlimit    CPU/memory/file-size limits and a scratch directory only (weak)

`pacman-ai doctor` reports which mode you have; on Kali:  sudo apt install bubblewrap
"""
from __future__ import annotations

from ..compat import python_cmd

import os
import shutil
import signal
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


def _try(cmd: list[str]) -> bool:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=8).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Sandbox:
    SYS_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

    def __init__(self, tracker=None):
        self.tracker = tracker
        self.mode = self._detect()

    def _detect(self) -> str:
        if os.name == "nt":              # Windows has no bubblewrap/namespaces: be honest instead of pretending
            return "windows"
        if shutil.which("bwrap") and _try(["bwrap", "--ro-bind", "/", "/", "--unshare-all", "--die-with-parent", "true"]):
            return "bwrap"
        if shutil.which("firejail") and _try(["firejail", "--quiet", "--noprofile", "true"]):
            return "firejail"
        if shutil.which("unshare") and _try(["unshare", "-r", "-n", "true"]):
            return "unshare"
        return "rlimit"

    def describe(self) -> str:
        return {"bwrap": "bubblewrap (strong isolation)", "firejail": "firejail (strong isolation)",
                "unshare": "namespaces: network blocked, filesystem NOT isolated (install bubblewrap)",
                "rlimit": "resource limits only (install bubblewrap for real isolation)",
                "windows": "Windows: a time limit and a scratch folder only. NO network or file isolation, the code runs as you, so it always asks first"}[self.mode]

    def _wrap(self, argv: list[str], work: Path, network: bool, ro: list[str], rw: list[str], env: dict) -> list[str]:
        if self.mode == "bwrap":
            cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                   "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/run", "--unshare-pid", "--unshare-ipc",
                   "--unshare-uts", "--die-with-parent", "--new-session", "--clearenv"]
            if not network:
                cmd.append("--unshare-net")
            for p in ro:
                cmd += ["--ro-bind", p, p]
            for p in rw + [str(work)]:
                cmd += ["--bind", p, p]
            for k, v in env.items():
                cmd += ["--setenv", k, v]
            return cmd + ["--chdir", str(work)] + argv
        if self.mode == "firejail":
            cmd = ["firejail", "--quiet", "--noprofile", "--private-dev", "--nosound", "--no3d", "--noroot", "--private=" + str(work)]
            if not network:
                cmd.append("--net=none")
            return cmd + ["--"] + argv
        if self.mode == "unshare":
            cmd = ["unshare", "-r", "-p", "-f", "--mount-proc"] + ([] if network else ["-n"])
            return cmd + argv
        return argv

    def run(self, argv: list[str], timeout: float = 20, network: bool = False, mem_mb: int | None = 1024,
            ro: list[str] | None = None, rw: list[str] | None = None, env: dict | None = None,
            cwd: Path | None = None) -> RunResult:
        timeout = max(1.0, min(float(timeout), 300.0))
        work = Path(cwd) if cwd else paths.sub("sandbox") / uuid.uuid4().hex[:10]
        work.mkdir(parents=True, exist_ok=True)
        base_env = {"PATH": self.SYS_PATH, "HOME": str(work), "LANG": "C.UTF-8", "TMPDIR": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
        if os.name == "nt":                                   # Windows programs need SystemRoot/PATH/TEMP to start at all
            base_env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "PATHEXT", "COMSPEC", "WINDIR", "APPDATA", "LOCALAPPDATA")}
            base_env.update({"HOME": str(work), "TEMP": str(work), "TMP": str(work), "PYTHONDONTWRITEBYTECODE": "1"})
        base_env.update(env or {})
        cmd = self._wrap(argv, work, network, [str(p) for p in (ro or [])], [str(p) for p in (rw or [])], base_env)
        if shutil.which("prlimit"):
            lim = ["prlimit", f"--cpu={int(timeout) + 5}", "--fsize=104857600", "--nofile=256"]
            if mem_mb:
                lim.append(f"--as={mem_mb * 1024 * 1024}")
            cmd = lim + cmd
        t0 = time.time()
        proc = subprocess.Popen(cmd, cwd=str(work), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, errors="replace", **child_flags(),
                                env=base_env if self.mode != "bwrap" else {"PATH": self.SYS_PATH})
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
            if self.tracker:
                self.tracker.untrack(proc)
            if cwd is None:
                shutil.rmtree(work, ignore_errors=True)
        return RunResult(proc.returncode if proc.returncode is not None else -9, out or "", err or "", timed_out,
                         self.mode, time.time() - t0)

    def run_code(self, lang: str, code: str, timeout: float = 20, network: bool = False) -> RunResult:
        runners = {"python": ("main.py", [python_cmd(), "main.py"]), "py": ("main.py", [python_cmd(), "main.py"]),
                   "bash": ("main.sh", ["bash", "main.sh"]), "sh": ("main.sh", ["bash", "main.sh"]),
                   "node": ("main.js", ["node", "main.js"]), "javascript": ("main.js", ["node", "main.js"])}
        if lang.lower() not in runners:
            raise ValueError(f"unsupported language '{lang}' (use python, bash or node)")
        fname, argv = runners[lang.lower()]
        work = paths.sub("sandbox") / uuid.uuid4().hex[:10]
        work.mkdir(parents=True, exist_ok=True)
        (work / fname).write_text(code, encoding="utf-8")
        try:
            return self.run(argv, timeout=timeout, network=network, cwd=work, mem_mb=None if "node" in argv[0] else 1024)
        finally:
            shutil.rmtree(work, ignore_errors=True)

"""TEST SUPPORT ONLY - not a supported platform.

Pakman runs on Windows 10/11 only. Its unit tests are portable so they can also run in a developer container; there, these stand-ins
replace the Windows-only process helpers in pacman_ai.compat and the PowerShell shell in computer.terminal. On Windows nothing here
is used (install() returns immediately), so the Windows CI run exercises the real product code."""
import os
import signal
import subprocess
import sys

ORIGINAL = {}          # the real (Windows) product functions, so tests can still check them directly


def product(name):
    """The real pacman_ai function (compat.<name>, or 'shell_argv' from computer.terminal), even when the harness is installed."""
    if name in ORIGINAL:
        return ORIGINAL[name]
    if name == "shell_argv":
        from pacman_ai.computer import terminal
        return terminal.shell_argv
    from pacman_ai import compat
    return getattr(compat, name)


def install() -> None:
    if os.name == "nt":
        return
    if not os.environ.get("LOCALAPPDATA"):                 # Windows always has it; mission workspaces live under it
        import tempfile
        os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="pakman-test-localappdata-")
    from pacman_ai import compat

    def child_flags():
        return {"start_new_session": True}

    def kill_tree(proc):
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass

    def kill_pid(pid):
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass

    def pid_alive(pid):
        if not pid:
            return False
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False

    def try_lock_file(path):
        import fcntl
        f = open(path, "a+", encoding="utf-8")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            f.close()
            return None

    for name, fn in (("child_flags", child_flags), ("kill_tree", kill_tree), ("kill_pid", kill_pid), ("pid_alive", pid_alive),
                     ("try_lock_file", try_lock_file), ("is_admin", lambda: False), ("python_cmd", lambda: sys.executable),
                     ("total_ram_bytes", lambda: 16 * 1024 ** 3)):
        ORIGINAL.setdefault(name, getattr(compat, name))
        setattr(compat, name, fn)
    class NoJob:                                  # the dev container has no Windows job objects: run without limits (tests only)
        def add(self, proc):
            pass

        def close(self):
            pass
    from pacman_ai.dev import sandbox
    ORIGINAL.setdefault("_job", sandbox._job)
    sandbox._job = lambda mem_mb: NoJob()
    if hasattr(os, "geteuid") and os.geteuid() == 0:   # containers run as root: Chromium needs --no-sandbox there (tests only)
        from pacman_ai.computer import autobrowser
        autobrowser.Session.EXTRA_ARGS = ["--no-sandbox"]
    def win_snapshot(prev_ticks, prev_time):        # labelled stand-in for monitor_win.snapshot: the container's own processes
        procs = []
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open(f"/proc/{d}/comm", encoding="utf-8") as f:
                    name = f.read().strip()
            except OSError:
                continue
            try:
                with open(f"/proc/{d}/statm", encoding="utf-8") as f:
                    rss = int(f.read().split()[1]) * 4096
            except (OSError, ValueError, IndexError):
                rss = 0
            procs.append({"pid": int(d), "name": name, "ppid": 0, "user": "", "uid": 0, "exe": name, "cmd": name, "rss": rss,
                          "ticks": 0, "start": 0, "cpu": 0.0})
        return procs, {}, 0.0
    from pacman_ai.security import monitor_win
    ORIGINAL.setdefault("win_snapshot", monitor_win.snapshot)
    monitor_win.snapshot = win_snapshot
    from pacman_ai.ext import api                   # the container has no Windows named pipes: a Unix socket in the test home
    from pacman_ai import paths
    api.FAMILY = "AF_UNIX"
    api.address = lambda: str(paths.file("api.sock"))
    from pacman_ai.computer import terminal
    ORIGINAL.setdefault("shell_argv", terminal.shell_argv)
    terminal.shell_argv = lambda command: ["sh", "-c", command]

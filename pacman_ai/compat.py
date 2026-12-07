"""Platform differences in one place, so the rest of Pakman doesn't sprinkle `if windows` everywhere.

On Windows: no /proc, no process groups/sessions, no POSIX signals, no fcntl/pwd, no Unix sockets, and a GUI app must never flash a
console window for every child process. Everything here degrades to a safe no-op/empty answer instead of crashing."""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


def child_flags() -> dict:
    """Popen keyword arguments that run a child in its own group/session so the emergency stop can kill the whole tree."""
    if IS_WIN:
        return {"creationflags": CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill a process and everything it started."""
    if proc.poll() is not None:
        return
    if IS_WIN:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        return
    import signal
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def kill_pid(pid: int) -> None:
    if IS_WIN:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))], capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    import signal
    try:
        os.kill(int(pid), signal.SIGKILL)
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if IS_WIN:
        try:
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, int(pid))            # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return bool(ok) and code.value == 259                    # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def is_admin() -> bool:
    """root on Linux, an elevated (Administrator) process on Windows."""
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:  # noqa: BLE001
            return False
    return os.geteuid() == 0


def temp_roots() -> list[str]:
    if IS_WIN:
        return [tempfile.gettempdir()]
    return ["/tmp", "/var/tmp", "/dev/shm"]


def try_lock_file(path):
    """Non-blocking exclusive lock on a file. Returns the open file (keep a reference) or None if somebody else holds it."""
    f = open(path, "a+", encoding="utf-8")
    try:
        if IS_WIN:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def python_cmd() -> str:
    """The command that starts Python: 'python3' on Linux/macOS; on Windows whichever of python / py is installed (there is no 'python3')."""
    if not IS_WIN:
        return "python3"
    # WindowsApps' python.exe is an App Execution Alias, not the interpreter.
    # It can open interactively but often fails when a sandboxed child process
    # tries to launch it. Prefer the real interpreter running Pakman when the
    # PATH result is that alias.
    found = shutil.which("python") or shutil.which("py")
    if found and "\\windowsapps\\" in found.replace("/", "\\").lower():
        running = os.path.abspath(sys.executable)
        if os.path.basename(running).lower().startswith("python") and os.path.isfile(running):
            return running
    return found or "python"


def which_any(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def total_ram_bytes() -> int:
    if IS_WIN:
        return win_memory().get("MemTotal", 0)
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


def win_memory() -> dict:
    """{"MemTotal": bytes, "MemAvailable": bytes} on Windows (GlobalMemoryStatusEx)."""
    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
    try:
        ms = MS()
        ms.dwLength = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
            return {"MemTotal": int(ms.ullTotalPhys), "MemAvailable": int(ms.ullAvailPhys)}
    except Exception:  # noqa: BLE001
        pass
    return {}


def win_uptime() -> float:
    try:
        return ctypes.windll.kernel32.GetTickCount64() / 1000.0
    except Exception:  # noqa: BLE001
        return 0.0


def win_cpu_times() -> tuple[int, int]:
    """(total, idle) cumulative CPU time on Windows."""
    class FT(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]
    try:
        idle, kern, user = FT(), FT(), FT()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
        v = lambda t: (t.hi << 32) | t.lo      # noqa: E731
        return v(kern) + v(user), v(idle)       # kernel time already includes idle time
    except Exception:  # noqa: BLE001
        return 0, 0


def patch_popen_hidden() -> None:
    """Windows GUI apps flash a black console window for every child process. Make every Popen hidden unless the caller said otherwise."""
    if not IS_WIN or getattr(subprocess.Popen, "_pacman_hidden", False):
        return
    orig = subprocess.Popen.__init__

    def init(self, *a, **kw):
        kw["creationflags"] = kw.get("creationflags", 0) | CREATE_NO_WINDOW
        orig(self, *a, **kw)
    subprocess.Popen.__init__ = init
    subprocess.Popen._pacman_hidden = True


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))

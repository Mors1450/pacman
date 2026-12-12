"""Windows process and network inventory helpers."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from ctypes import wintypes

from ..compat import CREATE_NO_WINDOW

TEMP_MARKERS = ("\\appdata\\local\\temp\\", "\\windows\\temp\\", "\\downloads\\", "\\$recycle.bin\\")

_NETSTAT = re.compile(r"^\s*(TCP|UDP)\s+(\S+):(\d+)\s+(\S+):(\S+)\s+(?:(\S+)\s+)?(\d+)\s*$", re.I)


def _state(s: str | None) -> str:
    s = (s or "").upper()
    return {"LISTENING": "LISTEN", "SYN_SENT": "SYN_SENT", "SYN_RECEIVED": "SYN_RECV", "FIN_WAIT_1": "FIN_WAIT1", "FIN_WAIT_2": "FIN_WAIT2"}.get(s, s)


def parse_netstat(text: str) -> list[dict]:
    """Parse Windows netstat -ano output into normalized connection rows."""
    rows = []
    for line in text.splitlines():
        m = _NETSTAT.match(line)
        if not m:
            continue
        proto, laddr, lport, raddr, rport, state, pid = m.groups()
        proto = proto.lower()
        laddr, raddr = laddr.strip("[]"), raddr.strip("[]")
        if ":" in laddr and proto == "tcp":
            proto = "tcp6"
        if proto.startswith("udp"):
            state = "UDP"
        rport_i = int(rport) if rport.isdigit() else 0
        rows.append({"proto": proto, "laddr": laddr, "lport": int(lport), "raddr": raddr if raddr != "*" else "0.0.0.0",
                     "rport": rport_i, "state": _state(state) if proto.startswith("tcp") else "UDP", "uid": 0, "inode": "", "pid": int(pid)})
    return rows


def connections(names: dict[int, str] | None = None) -> list[dict]:
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=15, creationflags=CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = parse_netstat(out)
    names = names if names is not None else process_names()
    for row in rows:
        row["process"] = names.get(row["pid"], "?")
    return rows


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _PMC(ctypes.Structure):                      # PROCESS_MEMORY_COUNTERS
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def _kernel32():
    """Load kernel32 with explicit pointer-sized handle and Win32 parameter declarations."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
    k.Process32FirstW.restype = wintypes.BOOL
    k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
    k.Process32NextW.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
                                  ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)]
    k.GetProcessTimes.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    k.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    return k


def _walk() -> list[tuple[int, int, str]]:
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    out = []
    try:
        entry = _PE32()
        entry.dwSize = ctypes.sizeof(_PE32)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return out


def process_names() -> dict[int, str]:
    try:
        return {pid: name for pid, _pp, name in _walk()}
    except Exception:  # noqa: BLE001
        return {}


def _memory(k, handle) -> int:
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(_PMC)
    return int(pmc.WorkingSetSize) if k.K32GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb) else 0


def _info(k, pid: int) -> tuple[str, int, int]:
    """(exe path, CPU 100-ns ticks, working set bytes) with one handle. Protected processes give ("", 0, 0)."""
    handle = k.OpenProcess(0x1000 | 0x0010, False, pid) or k.OpenProcess(0x1000, False, pid)   # QUERY_LIMITED (+ VM_READ when allowed)
    if not handle:
        return "", 0, 0
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        exe = buf.value if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
        created, exited, kernel, user = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        ticks = 0
        if k.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)):
            ticks = ((kernel.dwHighDateTime << 32) | kernel.dwLowDateTime) + ((user.dwHighDateTime << 32) | user.dwLowDateTime)
        return exe, ticks, _memory(k, handle)
    finally:
        k.CloseHandle(handle)


def snapshot(prev_ticks: dict[int, int], prev_time: float) -> tuple[list[dict], dict[int, int], float]:
    """All processes with CPU percentage since the last call."""
    now = time.time()
    dt = max(0.001, now - prev_time) if prev_time else 0.0
    ncpu = os.cpu_count() or 1
    processes, ticks = [], {}
    try:
        walked = _walk()
    except Exception:  # noqa: BLE001
        walked = []
    k = _kernel32() if walked else None
    for pid, ppid, name in walked:
        if pid == 0:
            continue
        exe, tick, rss = _info(k, pid)
        ticks[pid] = tick
        cpu = 0.0
        if dt and pid in prev_ticks and tick >= prev_ticks[pid]:
            cpu = 100.0 * ((tick - prev_ticks[pid]) / 1e7) / dt
        processes.append({"pid": pid, "name": name, "ppid": ppid, "user": "", "uid": 0, "exe": exe, "cmd": exe or name, "rss": rss,
                          "ticks": tick, "start": 0, "cpu": min(cpu, 100.0 * ncpu)})
    return processes, ticks, now


def is_temp_exe(exe: str) -> bool:
    e = (exe or "").lower()
    return any(marker in e for marker in TEMP_MARKERS)

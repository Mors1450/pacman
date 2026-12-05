"""Windows versions of the process and network monitors (the Linux ones read /proc). Same output shapes, so the rest of the security
centre doesn't care which OS it runs on."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time

from ..compat import CREATE_NO_WINDOW

TEMP_MARKERS = ("\\appdata\\local\\temp\\", "\\windows\\temp\\", "\\downloads\\", "\\$recycle.bin\\")

_NETSTAT = re.compile(r"^\s*(TCP|UDP)\s+(\S+):(\d+)\s+(\S+):(\S+)\s+(?:(\S+)\s+)?(\d+)\s*$", re.I)


def _state(s: str | None) -> str:
    s = (s or "").upper()
    return {"LISTENING": "LISTEN", "SYN_SENT": "SYN_SENT", "SYN_RECEIVED": "SYN_RECV", "FIN_WAIT_1": "FIN_WAIT1", "FIN_WAIT_2": "FIN_WAIT2"}.get(s, s)


def parse_netstat(text: str) -> list[dict]:
    """Parse `netstat -ano` output into the same rows the Linux monitor produces."""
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
    for r in rows:
        r["process"] = names.get(r["pid"], "?")
    return rows


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("th32ProcessID", ctypes.c_ulong), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong), ("th32ParentProcessID", ctypes.c_ulong),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_ulong), ("szExeFile", ctypes.c_wchar * 260)]


def _walk() -> list[tuple[int, int, str]]:
    k = ctypes.windll.kernel32
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    out = []
    if snap in (-1, 0):
        return out
    try:
        pe = _PE32()
        pe.dwSize = ctypes.sizeof(_PE32)
        ok = k.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out.append((pe.th32ProcessID, pe.th32ParentProcessID, pe.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k.CloseHandle(snap)
    return out


def process_names() -> dict[int, str]:
    try:
        return {pid: name for pid, _pp, name in _walk()}
    except Exception:  # noqa: BLE001
        return {}


def _exe_path(pid: int) -> str:
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        return buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(h)


def _cpu_ticks(pid: int) -> int:
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return 0

    class FT(ctypes.Structure):
        _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]
    try:
        c, e, kt, ut = FT(), FT(), FT(), FT()
        if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
            return ((kt.hi << 32) | kt.lo) + ((ut.hi << 32) | ut.lo)
    finally:
        k.CloseHandle(h)
    return 0


def snapshot(prev_ticks: dict[int, int], prev_time: float) -> tuple[list[dict], dict[int, int], float]:
    """All processes with cpu% since the last call. Returns (procs, new_ticks, now)."""
    now = time.time()
    dt = max(0.001, now - prev_time) if prev_time else 0.0
    ncpu = os.cpu_count() or 1
    procs, ticks = [], {}
    try:
        walked = _walk()
    except Exception:  # noqa: BLE001
        walked = []
    for pid, ppid, name in walked:
        if pid == 0:
            continue
        exe = _exe_path(pid)
        t = _cpu_ticks(pid)
        ticks[pid] = t
        cpu = 0.0
        if dt and pid in prev_ticks and t >= prev_ticks[pid]:
            cpu = 100.0 * ((t - prev_ticks[pid]) / 1e7) / dt          # 100-nanosecond units -> seconds; 100% = one full core
        procs.append({"pid": pid, "name": name, "ppid": ppid, "user": "", "uid": 0, "exe": exe, "cmd": exe or name, "rss": 0,
                      "ticks": t, "start": 0, "cpu": min(cpu, 100.0 * ncpu)})
    return procs, ticks, now


def is_temp_exe(exe: str) -> bool:
    e = (exe or "").lower()
    return any(m in e for m in TEMP_MARKERS)

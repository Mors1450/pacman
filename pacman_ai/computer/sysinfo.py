"""System information on Windows (kernel32 / iphlpapi through ctypes, no dependencies); psutil is used only if present."""
from __future__ import annotations

import ctypes
import getpass
import os
import platform
import shutil
import time

from ..compat import win_cpu_times, win_memory, win_uptime


def os_release() -> str:
    """'Windows 11 Pro 23H2'-style name (Python reports Windows 11 as release '10'; build 22000+ is 11)."""
    try:
        rel, ver, _csd, _ptype = platform.win32_ver()
        build = int(ver.split(".")[-1]) if ver else 0
        name = "11" if rel == "10" and build >= 22000 else rel
        edition = platform.win32_edition() or ""
        return f"Windows {name} {edition}".strip() + (f" (build {build})" if build else "")
    except (AttributeError, ValueError):
        return platform.platform()


def _psutil():
    """Optional psutil (only for the page-file numbers); never a startup requirement."""
    try:
        import psutil
        return psutil
    except ImportError:
        return None


def system_drive() -> str:
    """The Windows drive root, e.g. 'C:\\' (SystemDrive; Windows always sets it)."""
    from pathlib import Path
    d = os.environ.get("SystemDrive")
    return d.rstrip("\\/") + "\\" if d else (Path.home().anchor or os.sep)


def meminfo() -> dict:
    return win_memory()


def uptime() -> float:
    return win_uptime()


def battery() -> dict | None:
    """{'percent', 'status'} from GetSystemPowerStatus; None on a desktop with no battery."""
    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
    try:
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
    except (AttributeError, OSError):
        return None
    return parse_power(s.ACLineStatus, s.BatteryFlag, s.BatteryLifePercent)


def parse_power(ac: int, flag: int, percent: int) -> dict | None:
    if flag == 128 or flag == 255 or percent == 255:              # 128 = no system battery, 255 = unknown
        return None
    status = "charging" if flag & 8 else ("plugged in" if ac == 1 else "on battery")
    return {"percent": int(percent), "status": status}


def on_battery(b: dict | None) -> bool:
    """True when running from the battery (not charging, not plugged in). parse_power() says 'on battery'."""
    return bool(b) and str(b.get("status", "")).lower() in ("on battery", "discharging")


def temperature() -> float | None:
    """Windows only exposes CPU temperature to administrators (ACPI thermal zones), so Pakman doesn't guess one."""
    return None


def net_bytes() -> tuple[int, int]:
    """Total bytes received/sent on all non-loopback adapters (iphlpapi GetIfTable). (0, 0) if Windows won't say."""
    try:
        ip = ctypes.windll.iphlpapi
    except AttributeError:
        return 0, 0
    size = ctypes.c_ulong(0)
    ip.GetIfTable(None, ctypes.byref(size), False)
    if not size.value:
        return 0, 0
    buf = ctypes.create_string_buffer(size.value)
    if ip.GetIfTable(buf, ctypes.byref(size), False) != 0:
        return 0, 0
    return parse_if_table(buf.raw)


ROW = 860                                    # sizeof(MIB_IFROW): 512 name + 23 DWORDs/bytes + 256 description, 4-byte aligned


def parse_if_table(raw: bytes) -> tuple[int, int]:
    """MIB_IFTABLE bytes -> (in, out) octets, skipping loopback (type 24). Pure, so it's tested with a built table."""
    import struct
    n = struct.unpack_from("<I", raw, 0)[0]
    rx = tx = 0
    for i in range(n):
        o = 4 + i * ROW
        if o + ROW > len(raw):
            break
        if_type = struct.unpack_from("<I", raw, o + 516)[0]
        if if_type == 24:
            continue
        rx += struct.unpack_from("<I", raw, o + 552)[0]          # dwInOctets
        tx += struct.unpack_from("<I", raw, o + 576)[0]          # dwOutOctets
    return rx, tx


def brief() -> str:
    return (f"host={platform.node()} os={os_release()} "
            f"user={getpass.getuser()} cwd={os.getcwd()} python={platform.python_version()}")


def fmt_uptime(sec: float) -> str:
    d, r = divmod(int(sec), 86400)
    h, r = divmod(r, 3600)
    return (f"{d}d " if d else "") + f"{h}h {r // 60}m"


class SystemSampler:
    """Call sample() periodically; CPU% and network rates are computed from the previous call."""

    def __init__(self):
        self._cpu: tuple[int, int] | None = None
        self._net: tuple[float, int, int] | None = None

    @staticmethod
    def _cpu_now() -> tuple[int, int]:
        return win_cpu_times()

    @staticmethod
    def _net_now() -> tuple[int, int]:
        return net_bytes()

    def sample(self) -> dict:
        total, idle = self._cpu_now()
        cpu = 0.0
        if self._cpu:
            dt, di = total - self._cpu[0], idle - self._cpu[1]
            cpu = max(0.0, min(100.0, 100.0 * (dt - di) / dt)) if dt > 0 else 0.0
        self._cpu = (total, idle)

        rx, tx = self._net_now()
        now = time.time()
        rx_bps = tx_bps = 0.0
        if self._net:
            el = max(now - self._net[0], 0.001)
            rx_bps, tx_bps = max(0, rx - self._net[1]) / el, max(0, tx - self._net[2]) / el
        self._net = (now, rx, tx)

        mem = meminfo()
        mt, ma = mem.get("MemTotal", 1), mem.get("MemAvailable", 0)
        st, sf = mem.get("SwapTotal", 0), mem.get("SwapFree", 0)
        ps = _psutil()
        if ps:
            try:
                swap = ps.swap_memory()                     # the Windows page file
                st, sf = int(swap.total), int(swap.free)
            except (AttributeError, OSError):
                pass
        du = shutil.disk_usage(system_drive())
        load = None                                         # Windows has no load average: don't show fake zeroes
        return {
            "ts": now, "cpu": cpu, "cores": os.cpu_count() or 1,
            "mem_pct": 100.0 * (mt - ma) / mt if mt else 0.0, "mem_used": mt - ma, "mem_total": mt,
            "swap_pct": 100.0 * (st - sf) / st if st else 0.0,
            "disk_pct": 100.0 * du.used / du.total if du.total else 0.0, "disk_free": du.free, "disk_total": du.total,
            "load": load, "uptime": uptime(), "rx_bps": rx_bps, "tx_bps": tx_bps,
            "temp": temperature(), "battery": battery(),
        }


def info_text(sample: dict | None = None) -> str:
    from ..util import human_bytes
    s = sample or SystemSampler().sample()
    lines = [
        f"OS: {os_release()}  |  host {platform.node()}",
        f"Uptime: {fmt_uptime(s['uptime'])}  |  load {'n/a' if s.get('load') is None else ' '.join(f'{v:.2f}' for v in s['load'])}  |  {s['cores']} cores",
        f"CPU: {s['cpu']:.0f}%  |  Memory: {s['mem_pct']:.0f}% ({human_bytes(s['mem_used'])} / {human_bytes(s['mem_total'])})  |  Swap: {s['swap_pct']:.0f}%",
        f"Disk: {s['disk_pct']:.0f}% used, {human_bytes(s['disk_free'])} free",
    ]
    if s.get("temp") is not None:
        lines.append(f"Temperature: {s['temp']:.0f}°C")
    if s.get("battery"):
        lines.append(f"Battery: {s['battery']['percent']}% ({s['battery']['status']})")
    return "\n".join(lines)

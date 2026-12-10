"""Windows system telemetry with a small POSIX test-harness fallback."""
from __future__ import annotations

import getpass
import glob
import os
import platform
import shutil
import time


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _windows() -> bool:
    from ..compat import IS_WIN
    return IS_WIN


def _psutil():
    """Return optional psutil without making it a startup requirement."""
    try:
        import psutil
        return psutil
    except ImportError:
        return None


def os_release() -> str:
    if _windows():
        return platform.platform()
    for line in _read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.platform()


def meminfo() -> dict:
    from ..compat import win_memory
    if _windows():
        return win_memory()
    d = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        try:
            d[k] = int(v.split()[0]) * 1024
        except (ValueError, IndexError):
            pass
    return d


def uptime() -> float:
    from ..compat import win_uptime
    if _windows():
        return win_uptime()
    try:
        return float(_read("/proc/uptime").split()[0])
    except (ValueError, IndexError):
        return 0.0


def battery() -> dict | None:
    if _windows():
        ps = _psutil()
        try:
            b = ps.sensors_battery() if ps else None
            if b is not None and b.percent is not None:
                return {"percent": int(b.percent), "status": "charging" if b.power_plugged else "discharging"}
        except (AttributeError, OSError):
            pass
        return None
    for base in glob.glob("/sys/class/power_supply/BAT*"):
        cap = _read(base + "/capacity").strip()
        if cap.isdigit():
            return {"percent": int(cap), "status": _read(base + "/status").strip() or "unknown"}
    return None


def temperature() -> float | None:
    # Windows does not expose a reliable, generally available CPU temperature API.
    if _windows():
        return None
    temps = []
    for z in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            temps.append(int(_read(z).strip()) / 1000)
        except ValueError:
            pass
    return max(temps) if temps else None


def brief() -> str:
    return (f"host={platform.node()} os={os_release()} kernel={platform.release()} "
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
        from ..compat import win_cpu_times
        if _windows():
            return win_cpu_times()
        parts = _read("/proc/stat").splitlines()[0].split()[1:]
        vals = [int(x) for x in parts[:8]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle

    @staticmethod
    def _net_now() -> tuple[int, int]:
        if _windows():
            ps = _psutil()
            try:
                counters = ps.net_io_counters() if ps else None
                return (int(counters.bytes_recv), int(counters.bytes_sent)) if counters else (0, 0)
            except (AttributeError, OSError):
                return 0, 0
        rx = tx = 0
        for line in _read("/proc/net/dev").splitlines()[2:]:
            name, _, rest = line.partition(":")
            if name.strip() == "lo":
                continue
            f = rest.split()
            if len(f) >= 9:
                rx, tx = rx + int(f[0]), tx + int(f[8])
        return rx, tx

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
        ps = _psutil() if _windows() else None
        if ps:
            try:
                swap = ps.swap_memory()
                st, sf = int(swap.total), int(swap.free)
            except (AttributeError, OSError):
                pass
        disk_root = (os.environ.get("SystemDrive", "C:").rstrip(chr(92) + "/") + chr(92)) if _windows() else "/"
        du = shutil.disk_usage(disk_root)
        if _windows():
            load = None  # Windows has no Unix load-average metric; don't display fake zeroes.
        else:
            try:
                load = os.getloadavg()
            except (OSError, AttributeError):
                load = None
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
    load = "n/a" if s.get("load") is None else " ".join(f"{v:.2f}" for v in s["load"])
    lines = [
        f"OS: {os_release()}  |  kernel {platform.release()}  |  host {platform.node()}",
        f"Uptime: {fmt_uptime(s['uptime'])}  |  load {load}  |  {s['cores']} cores",
        f"CPU: {s['cpu']:.0f}%  |  Memory: {s['mem_pct']:.0f}% ({human_bytes(s['mem_used'])} / {human_bytes(s['mem_total'])})  |  Swap: {s['swap_pct']:.0f}%",
        f"Disk: {s['disk_pct']:.0f}% used, {human_bytes(s['disk_free'])} free",
    ]
    if s.get("temp") is not None:
        lines.append(f"Temperature: {s['temp']:.0f}°C")
    if s.get("battery"):
        lines.append(f"Battery: {s['battery']['percent']}% ({s['battery']['status']})")
    return "\n".join(lines)

"""'Is my computer running slow? / Why is my PC slow?': a real diagnosis from measured numbers, changing nothing.

Measured: CPU per process over a short sample, memory in use, free space on the Windows drive, time since the last restart,
battery saver / running on battery, and how many apps start with Windows. `diagnose` is pure (unit-tested); `measure` reads the
real PC (CI-Windows). Every suggestion names what to do; nothing is ended, deleted or changed without your say."""
from __future__ import annotations

import shutil
import time

GB = 1024 ** 3


def diagnose(procs: list[dict], mem_total: int, mem_avail: int, disk_total: int, disk_free: int, uptime_s: float,
             battery: dict | None = None, startup_on: int = 0, ncpu: int = 1) -> list[tuple[int, str]]:
    """Findings as (severity 0-3, sentence), worst first. procs: [{'name','cpu','rss'}] with cpu = % of the WHOLE machine."""
    out: list[tuple[int, str]] = []
    busy = sorted((p for p in procs if p.get("cpu", 0) >= 15), key=lambda p: -p["cpu"])
    total_cpu = min(100.0, sum(p.get("cpu", 0) for p in procs))
    if busy:
        names = ", ".join(f"{p['name']} ({p['cpu']:.0f}%)" for p in busy[:3])
        sev = 3 if total_cpu >= 85 else 2
        out.append((sev, f"The processor is {total_cpu:.0f}% busy - mostly {names}. Closing or waiting for "
                         f"{'it' if len(busy) == 1 else 'them'} is the quickest fix (say 'close {busy[0]['name'].removesuffix('.exe')}' if you're done with it)."))
    if mem_total:
        used = 1 - mem_avail / mem_total
        if used >= 0.85:
            hogs = ", ".join(f"{p['name']} ({p['rss'] / GB:.1f} GB)" for p in sorted(procs, key=lambda p: -p.get("rss", 0))[:3]
                              if p.get("rss", 0) > 0)
            detail = f" Biggest users: {hogs}." if hogs else ""
            out.append((3 if used >= 0.93 else 2, f"Memory is {used:.0%} full ({mem_avail / GB:.1f} GB of {mem_total / GB:.0f} GB free), "
                                                  f"so there is little headroom; Windows may need to page memory to disk under load.{detail}"))
    if disk_total:
        free = disk_free / disk_total
        if free < 0.10 or disk_free < 10 * GB:
            out.append((3 if free < 0.05 else 2, f"The Windows drive is nearly full ({disk_free / GB:.1f} GB free, {free:.0%}). "
                                                 "Say 'clean up my pc' to see what can safely go."))
    if uptime_s >= 7 * 86400:
        out.append((1, f"It hasn't restarted in {uptime_s / 86400:.0f} days - a restart clears leaked memory and finishes updates."))
    if battery and str(battery.get("status", "")).lower() in ("on battery", "discharging"):
        out.append((1, "It's running on battery, which Windows slows down to save power - plug it in for full speed."))
    if startup_on >= 12:
        out.append((1, f"{startup_on} apps start with Windows, which slows signing in - say 'what starts with windows' to turn some off."))
    return sorted(out, key=lambda f: -f[0])


def report(findings: list[tuple[int, str]], measured: str) -> str:
    if not findings:
        return f"Nothing is slowing it down right now. {measured}"
    head = "Yes - here's what's slowing it down:" if findings[0][0] >= 2 else "Nothing serious, but:"
    return head + "\n" + "\n".join(f"- {t}" for _s, t in findings) + f"\n({measured})"


def measure(monitor=None, sample_secs: float = 1.5) -> str:
    """Read the real PC and diagnose it (Windows)."""
    import os
    from . import sysinfo
    from ..security.monitor import ProcessMonitor
    mon = monitor or ProcessMonitor()
    mon.snapshot()                                   # CPU needs two readings: this one, and one after a short wait
    time.sleep(sample_secs)
    ncpu = os.cpu_count() or 1                       # the monitor counts one core as 100%: turn it into a share of the machine
    procs = [{"name": str(p.get("name") or "?"), "cpu": float(p.get("cpu") or 0) / ncpu, "rss": int(p.get("rss") or 0)}
             for p in mon.snapshot()]
    procs = [p for p in procs if p["name"].lower() not in ("system idle process", "idle", "[system process]")]
    mem = sysinfo.meminfo()
    du = shutil.disk_usage(sysinfo.system_drive())
    bat = sysinfo.battery()
    try:
        from ..winapp import startup_apps
        on = sum(1 for i in startup_apps.items() if i.get("enabled"))
    except Exception:  # noqa: BLE001 - a missing reading is left out, not guessed
        on = 0
    f = diagnose(procs, int(mem.get("MemTotal", 0)), int(mem.get("MemAvailable", 0)), du.total, du.free, sysinfo.uptime(), bat, on, ncpu)
    total_cpu = min(100.0, sum(p["cpu"] for p in procs))
    measured = (f"measured now: processor {total_cpu:.0f}% busy, memory "
                f"{(1 - mem.get('MemAvailable', 0) / mem['MemTotal']) if mem.get('MemTotal') else 0:.0%} used, "
                f"{du.free / GB:.0f} GB free on {sysinfo.system_drive()}, up {sysinfo.fmt_uptime(sysinfo.uptime())}")
    return report(f, measured)

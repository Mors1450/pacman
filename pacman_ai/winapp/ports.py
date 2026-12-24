"""Local servers and ports (blueprint 603): what is listening on which port, which program owns it, and whether other devices
on the network can reach it. Stopping one is a separate, approved action. It goes by the exact PID that owns the port and never
by a fuzzy name, it refuses Windows' own processes, and it checks afterwards that the port is really free.

Reading: `netstat -ano -p TCP` (and TCPv6) for listening sockets and their PIDs, plus a Toolhelp32 snapshot for process names.
"""
from __future__ import annotations

import subprocess
import time

# Windows' own processes: stopping them breaks the session, so Pakman never stops them for a port.
PROTECTED = {"system", "idle", "system idle process", "svchost.exe", "lsass.exe", "services.exe", "wininit.exe", "csrss.exe",
             "smss.exe", "winlogon.exe", "spoolsv.exe", "lsaiso.exe", "registry", "memory compression", "msmpeng.exe"}


def _netstat(run=None) -> str:
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=15,
                                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout)
    return (runner(["netstat", "-ano", "-p", "TCP"]) or "") + "\n" + (runner(["netstat", "-ano", "-p", "TCPv6"]) or "")


def _names() -> dict[int, str]:
    try:
        from ..intel.events import process_snapshot
        return {pid: name for pid, (name, _parent) in process_snapshot().items()}
    except (OSError, AttributeError):
        return {}


def listening(netstat: str | None = None, names: dict | None = None) -> list[dict]:
    """[{port, address, pid, process, exposed}] for listening TCP sockets, one per (port, pid), sorted by port.
    `exposed`: bound to every interface (0.0.0.0 / ::), so other devices on the network can connect."""
    text = _netstat() if netstat is None else netstat
    names = _names() if names is None else names
    seen: dict[tuple[int, int], dict] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        local, pid = parts[1], parts[4]
        host, _, port = local.rpartition(":")
        if not port.isdigit() or not pid.isdigit():
            continue
        host = host.strip("[]")
        key = (int(port), int(pid))
        exposed = host in ("0.0.0.0", "::", "*", "")
        row = seen.get(key)
        if row:
            row["exposed"] = row["exposed"] or exposed
            row["address"] = row["address"] if not exposed else host
            continue
        seen[key] = {"port": int(port), "address": host, "pid": int(pid), "process": names.get(int(pid), "") or f"PID {pid}",
                     "exposed": exposed}
    return sorted(seen.values(), key=lambda r: (r["port"], r["pid"]))


def owners(port: int, rows: list[dict] | None = None) -> list[dict]:
    return [r for r in (listening() if rows is None else rows) if r["port"] == int(port)]


def describe(port=None, rows: list[dict] | None = None) -> str:
    rows = listening() if rows is None else rows
    if port not in (None, ""):
        mine = owners(int(port), rows)
        if not mine:
            return f"Nothing is listening on port {int(port)}."
        return "\n".join(f"Port {r['port']}: {r['process']} (PID {r['pid']}) - "
                         + ("reachable from other devices on your network" if r["exposed"] else "this PC only") for r in mine)
    if not rows:
        return "No program is listening on a TCP port."
    out = [f"{len(rows)} listening port(s):"]
    for r in rows:
        out.append(f"  {r['port']:>5}  {r['process']} (PID {r['pid']})" + ("  [open to your network]" if r["exposed"] else ""))
    exposed = [r for r in rows if r["exposed"] and r["process"].lower() not in PROTECTED]
    if exposed:
        out.append("Open to your network: " + ", ".join(f"{r['process']}:{r['port']}" for r in exposed[:8])
                   + ". That is normal for some apps; a dev server should usually listen on 127.0.0.1 only.")
    return "\n".join(out)


def stop_preview(port) -> tuple[int, str]:
    try:
        mine = owners(int(port))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 3, f"stops the program listening on port {port}"
    if not mine:
        # still asks: something could start listening between this preview and the stop, and it must never be stopped unasked
        return 3, f"stops whatever listens on port {port} (nothing does right now)"
    return 3, "stops " + ", ".join(f"{r['process']} (PID {r['pid']})" for r in mine) + f" - listening on port {int(port)}"


def stop(port, pid=None, force=False, kill=None, wait: float = 5.0, rows_fn=None) -> str:
    """Stop the program that owns `port`. With `pid`, only if that PID still owns it. Verified: the port must be free after."""
    rows_fn = rows_fn or (lambda: owners(int(port)))
    mine = rows_fn()
    if not mine:
        return f"Nothing is listening on port {int(port)} - nothing to stop."
    if pid not in (None, "") and all(r["pid"] != int(pid) for r in mine):
        raise PermissionError(f"port {int(port)} now belongs to {', '.join(r['process'] + ' (PID ' + str(r['pid']) + ')' for r in mine)}, "
                              f"not PID {pid} - nothing was stopped")
    import os
    if any(r["pid"] == os.getpid() for r in mine):
        raise PermissionError(f"port {int(port)} is Pakman's own - use Quit instead")
    blocked = [r for r in mine if r["process"].lower() in PROTECTED or r["pid"] in (0, 4)]
    if blocked:
        raise PermissionError(f"{blocked[0]['process']} is part of Windows; Pakman won't stop it to free port {int(port)}")
    runner = kill or (lambda a: subprocess.run(a, capture_output=True, text=True, timeout=15,
                                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    for r in mine:
        runner(["taskkill", "/PID", str(r["pid"])] + (["/T", "/F"] if force else []))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not rows_fn():
            return f"Stopped {', '.join(r['process'] + ' (PID ' + str(r['pid']) + ')' for r in mine)}. Port {int(port)} is free now."
        time.sleep(0.25)
    still = rows_fn()
    return (f"Port {int(port)} is still in use by {', '.join(r['process'] + ' (PID ' + str(r['pid']) + ')' for r in still)}"
            + ("." if force else " - it ignored the polite request. Say 'force stop port " + str(int(port)) + "' to end it and its child processes."))

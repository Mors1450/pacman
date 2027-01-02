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


def connections(netstat: str | None = None) -> list[dict]:
    """Every TCP connection: [{local, remote, state, pid}] (listening ones included)."""
    text = _netstat() if netstat is None else netstat
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[4].isdigit():
            out.append({"local": parts[1], "remote": parts[2], "state": parts[3].upper(), "pid": int(parts[4])})
    return out


def app_network(name: str, netstat: str | None = None, names: dict | None = None) -> str:
    """Blueprint 430: what one app is doing on the network, from local facts only (no packet capture): its processes, the
    connections they have open (by state) and the ports they listen on. Exact process name match; nothing is changed."""
    want = str(name or "").strip().lower()
    if not want:
        raise ValueError("say which app, e.g. 'discord'")
    exe = want if want.endswith(".exe") else want + ".exe"
    names = _names() if names is None else names
    pids = {pid for pid, n in names.items() if str(n).lower() == exe}
    if not pids:
        return f"{exe} isn't running, so it has no network connections. Start it and ask again."
    conns = [c for c in connections(netstat) if c["pid"] in pids]
    est = [c for c in conns if c["state"] == "ESTABLISHED"]
    waiting = [c for c in conns if c["state"] in ("SYN_SENT",)]
    listen = sorted({c["local"].rpartition(":")[2] for c in conns if c["state"] == "LISTENING"})
    remotes = sorted({c["remote"].rpartition(":")[0].strip("[]") for c in est})
    out = [f"{exe}: {len(pids)} process(es), {len(est)} open connection(s)" + (f" to {len(remotes)} address(es)" if remotes else "")]
    if remotes:
        out.append("  talking to: " + ", ".join(remotes[:8]) + (" ..." if len(remotes) > 8 else ""))
    if waiting:
        out.append(f"  {len(waiting)} connection(s) stuck trying to connect (SYN_SENT) - the network, a firewall or the service is blocking it")
    if listen:
        out.append("  listening on port(s): " + ", ".join(listen[:10]))
    if not est and not waiting:
        out.append("  It has no open connections right now. If it should be online: check your internet ('why is my internet not working'), "
                   "a proxy ('am I behind a proxy') or whether the service itself is down.")
    return "\n".join(out)

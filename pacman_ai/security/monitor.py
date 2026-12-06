"""Process and network monitoring, built on /proc (no root or extra packages needed; psutil is not required).

* ProcessMonitor - lists processes, flags suspicious ones, reports newly started ones
* NetworkMonitor - listening ports and live connections, flags new listeners vs. a baseline
"""
from __future__ import annotations

import os
import re
import socket
import struct
import time

SUSPICIOUS_NAMES = {"xmrig", "minerd", "cpuminer", "kdevtmpfsi", "kinsing", "cryptonight", "ethminer", "nanominer",
                    "t-rex", "phoenixminer", "lolminer", "nbminer", "gminer", "xmr-stak"}
TEMP_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")
REVERSE_SHELL = re.compile(r"(bash\s+-i\s+>&\s*/dev/tcp/|/dev/tcp/\d|\bnc(at)?\s[^|;&\n]*\s-e\s|\bsocat\s[^|;&\n]*exec:|"
                           r"\bpython\S*\s+-c\s+[^|;&\n]*socket[^|;&\n]*connect|\bperl\s+-e\s+[^|;&\n]*socket|mkfifo\s+/tmp/\S+;\s*nc)", re.I)


def _win_temp(exe: str) -> bool:
    from .monitor_win import is_temp_exe
    return is_temp_exe(exe)


def _read(path: str) -> str:
    try:
        with open(path, errors="replace", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


# Well-known apps that open listening ports as part of normal use (Spotify Connect, Discord voice, Steam, NVIDIA overlay, game launchers...).
# A new port from one of these is not news - unless it runs from an odd place (temp folders), which the process scanner still flags.
KNOWN_LISTENER_APPS = frozenset({"spotify.exe", "discord.exe", "steam.exe", "steamwebhelper.exe", "nvidia overlay.exe", "nvidia share.exe", "nvcontainer.exe",
                                 "nvidia web helper.exe", "epicgameslauncher.exe", "battle.net.exe", "robloxplayerbeta.exe", "ollama.exe", "ollama app.exe",
                                 "msedge.exe", "chrome.exe", "firefox.exe", "teams.exe", "ms-teams.exe", "zoom.exe", "onedrive.exe", "dropbox.exe", "pakman.exe"})
WIN_NOISY_UDP = frozenset({"svchost.exe", "system", "dns.exe", "lsass.exe", "dasHost.exe".lower(), "searchhost.exe", "msedgewebview2.exe", "chrome.exe", "msedge.exe", "firefox.exe", "onedrive.exe", "spotify.exe", "discord.exe", "teams.exe"})


# Names that only ever belong in the Windows folder: malware loves to borrow them. Fake "updater" names are a classic too.
WIN_SYSTEM_NAMES = frozenset({"svchost.exe", "lsass.exe", "csrss.exe", "winlogon.exe", "services.exe", "smss.exe", "wininit.exe", "spoolsv.exe",
                              "taskhostw.exe", "dllhost.exe", "conhost.exe", "explorer.exe", "searchindexer.exe", "audiodg.exe", "runtimebroker.exe"})
WIN_FAKE_UPDATERS = frozenset({"windowsupdater.exe", "windowsupdate.exe", "winupdater.exe", "windowsdefender.exe", "windowshost.exe", "systemupdater.exe",
                               "windowsupdateservice.exe", "microsoftupdate.exe", "winupdate.exe", "windowsupdates.exe"})


WIN_OWN_ENGINE = frozenset({"llama-server.exe", "ollama.exe", "ollama app.exe", "ollama_llama_server.exe", "pakman.exe", "pacman.exe"})


def win_trusted_location(exe: str) -> bool:
    """Is this program inside the Windows folder or Program Files (where installed software lives)?"""
    e = os.path.normcase(str(exe)).replace("/", "\\")
    roots = [os.environ.get("SystemRoot", r"C:\Windows"), os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    return any(r and e.startswith(os.path.normcase(r).rstrip("\\") + "\\") for r in roots)


def _is_installer(exe: str, name: str) -> bool:
    """Setup programs unpack and run from Temp by design (Inno Setup: is-XXXX.tmp). Pakman's own installer must never alarm."""
    n = str(name).lower()
    return n.endswith(".tmp") and "\\is-" in os.path.normcase(str(exe)).replace("/", "\\") or n.startswith(("pakman-setup", "pacman-setup", "pakman", "pacman"))


def win_suspicious_home(exe: str) -> bool:
    """Programs that hide in the places malware likes: Roaming, ProgramData, a made-up 'cache' folder. Games and apps under Local\\Programs / Local are normal."""
    e = os.path.normcase(str(exe)).replace("/", "\\")
    return "\\appdata\\roaming\\" in e or "\\programdata\\" in e or "\\windowscache\\" in e


def win_masquerade(name: str, exe: str) -> list[tuple[str, str]]:
    """A program that wears a Windows file's name but runs from somewhere else, or a made-up 'Windows updater'."""
    n = str(name).lower()
    e = os.path.normcase(str(exe)).replace("/", "\\")
    if n in WIN_FAKE_UPDATERS and not e.startswith(os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")).rstrip("\\") + "\\"):
        return [("high", f"is named like a Windows component but is not one (real Windows updates don't run as '{name}'): {exe or 'location unknown'}")]
    if exe and n in WIN_SYSTEM_NAMES and not e.startswith(os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")).rstrip("\\") + "\\"):
        return [("high", f"pretends to be the Windows file {name} but runs from {exe}")]
    return []


class ProcessMonitor:
    def __init__(self):
        self._known: set[int] = set()
        self._prev_cpu: dict[int, int] = {}
        self._prev_total = 0
        self._hot: dict[int, int] = {}
        self._first = True
        self.ncpu = os.cpu_count() or 1

    @staticmethod
    def _one(pid: int) -> dict | None:
        base = f"/proc/{pid}"
        try:
            stat = open(f"{base}/stat", encoding="utf-8").read()
        except OSError:
            return None
        rp = stat.rfind(")")
        fields = stat[rp + 2:].split()
        name = stat[stat.find("(") + 1:rp]
        status = _read(f"{base}/status")
        uid = 0
        m = re.search(r"^Uid:\s+(\d+)", status, re.M)
        if m:
            uid = int(m.group(1))
        rss = 0
        m = re.search(r"^VmRSS:\s+(\d+)", status, re.M)
        if m:
            rss = int(m.group(1)) * 1024
        try:
            exe = os.readlink(f"{base}/exe")
        except OSError:
            exe = ""
        cmd = _read(f"{base}/cmdline").replace("\x00", " ").strip()
        try:
            import pwd
            user = pwd.getpwuid(uid).pw_name
        except (ImportError, KeyError):
            user = str(uid)
        return {"pid": pid, "name": name, "ppid": int(fields[1]), "user": user, "uid": uid, "exe": exe,
                "cmd": cmd or f"[{name}]", "rss": rss, "ticks": int(fields[11]) + int(fields[12]),
                "start": int(fields[19])}

    def snapshot(self) -> list[dict]:
        from ..compat import IS_WIN
        if IS_WIN:
            from . import monitor_win
            procs, self._win_ticks, self._win_time = monitor_win.snapshot(getattr(self, "_win_ticks", {}), getattr(self, "_win_time", 0.0))
            return procs
        procs = []
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                p = self._one(int(entry))
                if p:
                    procs.append(p)
        total = sum(int(x) for x in _read("/proc/stat").splitlines()[0].split()[1:8])
        dt = total - self._prev_total
        for p in procs:
            prev = self._prev_cpu.get(p["pid"])
            p["cpu"] = 100.0 * self.ncpu * (p["ticks"] - prev) / dt if (prev is not None and dt > 0) else 0.0
        self._prev_cpu = {p["pid"]: p["ticks"] for p in procs}
        self._prev_total = total
        return procs

    def assess(self, p: dict) -> list[tuple[str, str]]:
        """Returns [(severity, reason)] for one process."""
        out = []
        exe, name, cmd = p["exe"], p["name"].lower(), p["cmd"]
        if exe.endswith("(deleted)"):
            out.append(("high", "running from a binary that was deleted from disk"))
        elif (exe.startswith(TEMP_DIRS) or (os.name == "nt" and _win_temp(exe))) and not _is_installer(exe, name):
            out.append(("high", f"executable runs from a temporary location ({exe})"))
        if name in SUSPICIOUS_NAMES or any(s in cmd.lower() for s in ("stratum+tcp://", "--donate-level")):
            out.append(("high", "looks like a cryptocurrency miner"))
        if REVERSE_SHELL.search(cmd):
            out.append(("high", "command line looks like a reverse shell"))
        out += win_masquerade(name, exe)
        if os.name == "nt" and name in WIN_OWN_ENGINE:
            return out                                        # the AI engine itself is meant to use the CPU/GPU while thinking
        if p["cpu"] > 90:
            self._hot[p["pid"]] = self._hot.get(p["pid"], 0) + 1
            if self._hot[p["pid"]] >= 4:
                if os.name == "nt" and exe and not win_trusted_location(exe) and (win_suspicious_home(exe) or name in WIN_FAKE_UPDATERS):
                    out.append(("high", f"using nearly all your CPU ({p['cpu']:.0f}%) and it is not a standard Windows or installed program ({exe}). "
                                        "Open Task Manager, right-click it, 'Open file location', and scan it with Microsoft Defender"))
                elif os.name == "nt":
                    out.append(("low", f"sustained very high CPU ({p['cpu']:.0f}%)"))        # unknown path on Windows: a busy game/browser/updater is normal, not an alert
                else:
                    out.append(("medium", f"sustained very high CPU ({p['cpu']:.0f}%)"))
        else:
            self._hot.pop(p["pid"], None)
        return out

    def scan(self) -> tuple[list[dict], list[dict], list[dict]]:
        """Returns (all processes, new processes since last call, findings)."""
        procs = self.snapshot()
        pids = {p["pid"] for p in procs}
        new = [] if self._first else [p for p in procs if p["pid"] not in self._known]
        self._known, self._first = pids, False
        findings = []
        for p in procs:
            for sev, why in self.assess(p):
                findings.append({"sev": sev, "pid": p["pid"], "name": p["name"], "user": p["user"], "reason": why, "cmd": p["cmd"][:160]})
        for p in new:                                         # a brand-new process gets judged immediately too
            for sev, why in self.assess(p):
                if not any(f["pid"] == p["pid"] for f in findings):
                    findings.append({"sev": sev, "pid": p["pid"], "name": p["name"], "user": p["user"], "reason": why, "cmd": p["cmd"][:160]})
        return procs, new, findings


# ---------------------------------------------------------------- network

TCP_STATES = {"01": "ESTABLISHED", "02": "SYN_SENT", "03": "SYN_RECV", "04": "FIN_WAIT1", "05": "FIN_WAIT2",
              "06": "TIME_WAIT", "07": "CLOSE", "08": "CLOSE_WAIT", "09": "LAST_ACK", "0A": "LISTEN", "0B": "CLOSING"}


def _hex_ip(h: str) -> str:
    raw = bytes.fromhex(h)
    if len(raw) == 4:
        return socket.inet_ntoa(raw[::-1])
    words = struct.unpack("<4I", raw)
    return socket.inet_ntop(socket.AF_INET6, struct.pack(">4I", *words))


def parse_net(path: str, proto: str) -> list[dict]:
    rows = []
    for line in _read(path).splitlines()[1:]:
        f = line.split()
        if len(f) < 10:
            continue
        try:
            lip, lport = f[1].split(":")
            rip, rport = f[2].split(":")
            rows.append({"proto": proto, "laddr": _hex_ip(lip), "lport": int(lport, 16), "raddr": _hex_ip(rip),
                         "rport": int(rport, 16), "state": TCP_STATES.get(f[3], f[3]) if proto.startswith("tcp") else "UDP",
                         "uid": int(f[7]), "inode": f[9]})
        except (ValueError, OSError):
            continue
    return rows


def inode_owners() -> dict[str, tuple[int, str]]:
    owners = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            for fd in os.listdir(f"/proc/{entry}/fd"):
                try:
                    link = os.readlink(f"/proc/{entry}/fd/{fd}")
                except OSError:
                    continue
                if link.startswith("socket:["):
                    owners[link[8:-1]] = (int(entry), open(f"/proc/{entry}/comm", encoding="utf-8").read().strip())
        except OSError:
            continue                                         # other users' processes need root to inspect
    return owners


def is_local(ip: str) -> bool:
    return ip.startswith(("127.", "10.", "192.168.", "169.254.")) or ip in ("::1", "::", "0.0.0.0") \
        or re.match(r"172\.(1[6-9]|2\d|3[01])\.", ip) is not None or ip.startswith(("fe80", "fc", "fd"))


class NetworkMonitor:
    def __init__(self):
        self.baseline: set[tuple] | None = None

    def connections(self) -> list[dict]:
        from ..compat import IS_WIN
        if IS_WIN:
            from . import monitor_win
            return monitor_win.connections()
        rows = []
        for path, proto in (("/proc/net/tcp", "tcp"), ("/proc/net/tcp6", "tcp6"), ("/proc/net/udp", "udp"), ("/proc/net/udp6", "udp6")):
            rows += parse_net(path, proto)
        owners = inode_owners()
        for r in rows:
            pid_name = owners.get(r["inode"])
            r["pid"], r["process"] = pid_name if pid_name else (None, "?")
        return rows

    def listeners(self, conns: list[dict] | None = None) -> list[dict]:
        conns = conns if conns is not None else self.connections()
        seen, out = set(), []
        for c in conns:
            if (c["state"] == "LISTEN") or (c["proto"].startswith("udp") and c["rport"] == 0 and c["lport"] != 0):
                key = (c["proto"][:3], c["lport"], c["process"])
                if key not in seen:
                    seen.add(key)
                    c["exposed"] = c["laddr"] in ("0.0.0.0", "::")
                    out.append(c)
        return sorted(out, key=lambda c: c["lport"])

    def check(self) -> dict:
        conns = self.connections()
        listeners = self.listeners(conns)
        current = {(l["proto"][:3], l["lport"]) for l in listeners}
        new = []
        if self.baseline is None:
            self.baseline = current
        else:
            new = [l for l in listeners if (l["proto"][:3], l["lport"]) not in self.baseline]
            self.baseline |= current
        est = [c for c in conns if c["state"] == "ESTABLISHED" and not is_local(c["raddr"])]
        remotes: dict[str, int] = {}
        for c in est:
            remotes[c["raddr"]] = remotes.get(c["raddr"], 0) + 1
        if os.name == "nt":                         # Windows services open random UDP ports all day (mDNS, SSDP, DNS client...): normal, not news
            new = [l for l in new if not (l["proto"][:3].lower() == "udp" and str(l.get("process", "")).lower() in WIN_NOISY_UDP)]
            new = [l for l in new if str(l.get("process", "")).lower() not in KNOWN_LISTENER_APPS]
        findings = [{"sev": "medium" if l["laddr"] in ("0.0.0.0", "::") else "low",
                     "reason": f"new listening service on port {l['lport']}/{l['proto'][:3]} ({l['process']}, "
                               f"{'all interfaces' if l['laddr'] in ('0.0.0.0', '::') else l['laddr']})"} for l in new]
        if len(remotes) > 60:
            findings.append({"sev": "medium", "reason": f"unusually many distinct outbound peers ({len(remotes)})"})
        return {"listeners": listeners, "established": est, "remote_count": len(remotes), "new_listeners": new,
                "findings": findings, "total": len(conns), "ts": time.time()}

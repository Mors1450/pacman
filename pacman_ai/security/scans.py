"""Security scans: a fast configuration/hardening audit of the machine, with a fix hint for every finding."""
from __future__ import annotations

import glob
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

DANGEROUS_PORTS = {23: "telnet", 21: "ftp", 445: "SMB", 3389: "RDP", 5900: "VNC", 3306: "MySQL", 5432: "PostgreSQL",
                   6379: "Redis", 27017: "MongoDB", 9200: "Elasticsearch", 11211: "memcached", 2375: "Docker API"}


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace", encoding="utf-8")
    except OSError:
        return ""


def _sysctl(key: str) -> str | None:
    v = _read("/proc/sys/" + key.replace(".", "/")).strip()
    return v or None


def _active(unit: str) -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", unit], timeout=5, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def quick_audit(network_monitor=None, vault=None, audit=None, sandbox=None) -> list[dict]:
    f: list[dict] = []

    def add(sev, area, msg, fix=""):
        f.append({"sev": sev, "area": area, "msg": msg, "fix": fix})

    # SSH
    cfg = _read("/etc/ssh/sshd_config") + "\n" + "\n".join(_read(p) for p in glob.glob("/etc/ssh/sshd_config.d/*.conf"))
    if cfg.strip():
        def opt(name):
            m = re.findall(rf"^\s*{name}\s+(\S+)", cfg, re.I | re.M)
            return m[0].lower() if m else None
        ssh_on = _active("ssh") or _active("sshd")
        if opt("PermitRootLogin") in ("yes", "without-password", "prohibit-password") and opt("PermitRootLogin") == "yes":
            add("high", "ssh", "SSH allows root login with a password", "Set 'PermitRootLogin no' in /etc/ssh/sshd_config")
        if opt("PasswordAuthentication") == "yes" and ssh_on:
            add("medium", "ssh", "SSH password logins are enabled (brute-force target)", "Use keys: set 'PasswordAuthentication no'")
        if ssh_on:
            add("info", "ssh", "SSH server is running", "Stop it if you don't need remote access: sudo systemctl disable --now ssh")
    # accounts
    passwd = _read("/etc/passwd")
    uid0 = [l.split(":")[0] for l in passwd.splitlines() if l.count(":") >= 3 and l.split(":")[2] == "0" and not l.startswith("root:")]
    if uid0:
        add("high", "accounts", f"extra accounts with UID 0 (root powers): {', '.join(uid0)}", "Remove or change these accounts")
    shadow = _read("/etc/shadow")
    empty = [l.split(":")[0] for l in shadow.splitlines() if l.count(":") >= 2 and l.split(":")[1] == ""]
    if empty:
        add("high", "accounts", f"accounts with an EMPTY password: {', '.join(empty)}", "Set passwords with passwd, or lock them: passwd -l <user>")
    # sudo
    try:
        mode = stat.S_IMODE(os.stat("/etc/sudoers").st_mode)
        if mode & 0o022:
            add("high", "sudo", f"/etc/sudoers is writable by others ({oct(mode)})", "chmod 440 /etc/sudoers")
    except OSError:
        pass
    sudoers = _read("/etc/sudoers") + "".join(_read(p) for p in glob.glob("/etc/sudoers.d/*"))
    if re.search(r"^\s*[^#\s][^\n]*NOPASSWD:\s*ALL", sudoers, re.M):
        add("medium", "sudo", "passwordless sudo for ALL commands is configured", "Restrict NOPASSWD to the specific commands needed")
    # ssh keys
    sshdir = Path.home() / ".ssh"
    if sshdir.is_dir():
        if stat.S_IMODE(sshdir.stat().st_mode) & 0o077:
            add("medium", "ssh-keys", "~/.ssh is accessible by other users", "chmod 700 ~/.ssh")
        for key in sshdir.glob("id_*"):
            if not key.name.endswith(".pub") and stat.S_IMODE(key.stat().st_mode) & 0o077:
                add("high", "ssh-keys", f"private key {key.name} is readable by others", f"chmod 600 {key}")
        ak = sshdir / "authorized_keys"
        if ak.exists():
            n = len([l for l in ak.read_text(errors="ignore", encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")])
            if n:
                add("info", "ssh-keys", f"{n} SSH key(s) can log in as you", "Review ~/.ssh/authorized_keys and remove keys you don't recognise")
    # exposure
    if network_monitor is not None:
        try:
            for l in network_monitor.listeners():
                if l.get("exposed"):
                    port = l["lport"]
                    if port in DANGEROUS_PORTS:
                        add("high", "network", f"{DANGEROUS_PORTS[port]} (port {port}) is exposed on all interfaces [{l['process']}]",
                            "Bind it to 127.0.0.1 or firewall it")
                    elif port > 1024 or port in (22, 80, 443):
                        add("low", "network", f"port {port}/{l['proto'][:3]} is open on all interfaces [{l['process']}]",
                            "Bind to 127.0.0.1 if it's only for local use")
        except Exception:
            pass
    if not any(_active(u) for u in ("ufw", "nftables", "firewalld", "netfilter-persistent")):
        add("medium", "firewall", "no firewall service appears to be active", "sudo apt install ufw && sudo ufw default deny incoming && sudo ufw enable")
    # kernel hardening
    for key, bad, sev, msg, fix in [
        ("kernel.randomize_va_space", "0", "high", "ASLR is disabled", "sysctl -w kernel.randomize_va_space=2"),
        ("fs.protected_symlinks", "0", "medium", "symlink protection is off", "sysctl -w fs.protected_symlinks=1"),
        ("fs.protected_hardlinks", "0", "medium", "hardlink protection is off", "sysctl -w fs.protected_hardlinks=1"),
        ("kernel.kptr_restrict", "0", "low", "kernel pointers are exposed to users", "sysctl -w kernel.kptr_restrict=2"),
        ("net.ipv4.conf.all.accept_redirects", "1", "low", "ICMP redirects are accepted", "sysctl -w net.ipv4.conf.all.accept_redirects=0"),
    ]:
        if _sysctl(key) == bad:
            add(sev, "kernel", msg, fix)
    if _sysctl("net.ipv4.ip_forward") == "1":
        add("info", "kernel", "IP forwarding is on (normal for routers/VMs/containers)", "Disable if this isn't a router: sysctl -w net.ipv4.ip_forward=0")
    # cron
    cron = _read("/etc/crontab") + "".join(_read(p) for p in glob.glob("/etc/cron.d/*"))
    if shutil.which("crontab"):
        try:
            cron += subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            pass
    for line in cron.splitlines():
        if re.search(r"(curl|wget)[^#\n]*\|\s*(ba)?sh|/tmp/|/dev/shm/|base64\s+-d", line) and not line.strip().startswith("#"):
            add("high", "cron", f"suspicious scheduled job: {line.strip()[:100]}", "Inspect and remove it (crontab -e)")
    # disk
    du = shutil.disk_usage("/")
    if du.used / du.total > 0.9:
        add("medium", "system", f"root filesystem is {100 * du.used / du.total:.0f}% full", "Free space (apt clean, old logs, ~/.cache)")
    # updates
    if shutil.which("apt"):
        try:
            out = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=20).stdout
            n = max(0, len(out.strip().splitlines()) - 1)
            if n > 50:
                add("low", "updates", f"{n} packages can be upgraded", "sudo apt update && sudo apt full-upgrade")
        except (OSError, subprocess.TimeoutExpired):
            pass
    # Pakman itself
    home = Path(os.environ.get("PACMAN_HOME") or Path.home() / ".pacman")
    if home.exists() and stat.S_IMODE(home.stat().st_mode) & 0o077:
        add("medium", "pacman", f"{home} is accessible by other users", f"chmod 700 {home}")
    if vault is not None and not vault.exists():
        add("low", "pacman", "no credential vault created yet", "pacman-ai vault init")
    if audit is not None:
        ok, n, msg = audit.verify()
        if not ok:
            add("high", "pacman", f"AUDIT TRAIL TAMPERED: {msg}", "Someone edited Pakman's audit log - investigate")
    if sandbox is not None and sandbox.mode in ("rlimit", "unshare"):
        add("low", "pacman", f"sandbox is weak ({sandbox.mode})", "sudo apt install bubblewrap")
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    f.sort(key=lambda x: order[x["sev"]])
    return f


def format_audit(findings: list[dict]) -> str:
    if not findings:
        return "Security audit: no issues found."
    counts = {s: sum(1 for x in findings if x["sev"] == s) for s in ("high", "medium", "low", "info")}
    lines = ["Security audit: " + ", ".join(f"{n} {s}" for s, n in counts.items() if n), ""]
    for x in findings:
        lines.append(f"[{x['sev'].upper():6}] {x['area']}: {x['msg']}")
        if x["fix"]:
            lines.append(f"         fix: {x['fix']}")
    return "\n".join(lines)

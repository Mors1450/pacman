"""Suspicious-file detection and integrity monitoring.

Checks: executables/ELF binaries in temp dirs, deceptive double extensions, unexpected SUID/SGID files,
world-writable system files, packed (high-entropy) binaries, malware-style script content, the EICAR test
file, hashes from your own IOC list (~/.pacman/iocs.txt), and tamper detection on critical config files.
Optionally hands deep scanning to ClamAV if installed.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

from .. import paths

def _temp_roots() -> tuple:
    """/tmp & co on Linux; on Windows the real Temp folders (%TEMP%, %TMP%, Windows\\Temp) in both their short (RUNNER~1) and long spellings."""
    import tempfile
    roots = {"/tmp", "/var/tmp", "/dev/shm"} if os.name != "nt" else set()
    cands = [tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", ""), os.path.join(os.environ.get("SystemRoot", ""), "Temp") if os.name == "nt" else ""]
    for c in cands:
        if c:
            roots.add(os.path.normcase(c))
            try:
                roots.add(os.path.normcase(os.path.realpath(c)))
            except OSError:
                pass
    return tuple(sorted(roots))


TEMP_ROOTS = _temp_roots()
EICAR = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"
KNOWN_SUID = {
    "passwd", "sudo", "su", "mount", "umount", "newgrp", "chsh", "chfn", "gpasswd", "pkexec", "fusermount", "fusermount3",
    "ssh-keysign", "dbus-daemon-launch-helper", "ping", "ping6", "mtr-packet", "polkit-agent-helper-1", "unix_chkpwd",
    "chage", "expiry", "write", "wall", "crontab", "at", "ntfs-3g", "Xorg.wrap", "pppd", "traceroute", "mount.cifs",
    "mount.nfs", "umount.nfs", "ksu", "sudoedit", "sg", "bwrap", "chromium-sandbox", "chrome-sandbox", "snap-confine",
    "newuidmap", "newgidmap", "dumpcap", "arping", "plocate", "locate", "mlocate", "ssh-agent", "vmware-user-suid-wrapper",
    "VBoxHeadless", "VBoxSDL", "VBoxNetAdpCtl", "VBoxNetDHCP", "VBoxNetNAT", "VBoxVolInfo", "VirtualBoxVM", "staprun",
    "pt_chown", "Xorg", "ssh-keygen", "slocate", "gpg-agent", "ubuntu-core-launcher", "lppasswd", "userhelper", "pam_timestamp_check",
}
DOUBLE_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|txt|mp3|mp4|zip|rar|csv)\.(exe|sh|bat|cmd|scr|js|vbs|py|elf|bin|run|com|jar)$", re.I)
SCRIPT_BAD = [
    (re.compile(r"base64\s+(-d|--decode)[^|\n]*\|\s*(ba)?sh"), "decodes base64 straight into a shell"),
    (re.compile(r"/dev/tcp/\d"), "opens a raw TCP socket via /dev/tcp (reverse-shell pattern)"),
    (re.compile(r"(curl|wget)[^|\n]*\|\s*(sudo\s+)?(ba)?sh"), "downloads and pipes to a shell"),
    (re.compile(r"\bnc(at)?\b[^\n]*\s-e\s"), "netcat with -e (bind/reverse shell)"),
    (re.compile(r"exec\(\s*base64\.b64decode|eval\(\s*base64_decode|eval\(\s*atob\("), "executes base64-decoded code"),
    (re.compile(r"stratum\+tcp://|xmrig|--donate-level"), "references crypto-mining"),
    (re.compile(r"chmod\s+(\+x|7[0-7]{2})\s+/(tmp|dev/shm|var/tmp)/"), "marks a file in a temp dir executable"),
    (re.compile(r"crontab\s+-|echo\s+['\"].*\*\s+\*\s+\*.*\|\s*crontab"), "installs a cron job"),
    (re.compile(r"\.ssh/authorized_keys"), "touches SSH authorized_keys"),
]
SCRIPT_EXT = {".sh", ".bash", ".py", ".pl", ".php", ".js", ".rb", ".ps1"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".venv", "venv", ".mozilla", ".config", ".local", "snap", ".cargo", ".rustup", ".npm", ".pyenv", ".nvm"}
_POSIX_CRITICAL_FILES = [
    "/etc/passwd", "/etc/group", "/etc/sudoers", "/etc/ssh/sshd_config", "/etc/hosts",
    "/etc/crontab", "/etc/ld.so.preload", "/etc/shadow", "~/.bashrc", "~/.profile",
    "~/.zshrc", "~/.ssh/authorized_keys", "~/.ssh/config",
]
_POSIX_HIGH_IMPACT = {"/etc/sudoers", "/etc/ld.so.preload", "~/.ssh/authorized_keys", "/etc/passwd", "/etc/shadow"}


def critical_files(platform: str | None = None, environ: dict | None = None, home: str | None = None) -> list[str]:
    """Return integrity targets for the active platform; never use Linux paths on Windows."""
    platform = os.name if platform is None else platform
    if platform != "nt":
        return list(_POSIX_CRITICAL_FILES)
    import ntpath
    env = os.environ if environ is None else environ
    user_home = home or env.get("USERPROFILE") or str(Path.home())
    windows = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    roaming = env.get("APPDATA") or ntpath.join(user_home, "AppData", "Roaming")
    return [
        ntpath.join(windows, "System32", "drivers", "etc", "hosts"),
        ntpath.join(user_home, ".ssh", "authorized_keys"),
        ntpath.join(user_home, ".ssh", "config"),
        ntpath.join(user_home, "Documents", "PowerShell", "Microsoft.PowerShell_profile.ps1"),
        ntpath.join(user_home, "Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1"),
        ntpath.join(roaming, "Microsoft", "Windows", "PowerShell", "PSReadLine", "ConsoleHost_history.txt"),
    ]


def high_impact_files(platform: str | None = None, environ: dict | None = None, home: str | None = None) -> set[str]:
    """Files whose unexpected modification/removal should be raised as high severity."""
    platform = os.name if platform is None else platform
    if platform != "nt":
        return set(_POSIX_HIGH_IMPACT)
    import ntpath
    env = os.environ if environ is None else environ
    user_home = home or env.get("USERPROFILE") or str(Path.home())
    windows = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return {
        ntpath.normcase(ntpath.join(windows, "System32", "drivers", "etc", "hosts")),
        ntpath.normcase(ntpath.join(user_home, ".ssh", "authorized_keys")),
    }


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def _sha256(path: str) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def group_findings(findings: list[dict], min_group: int = 4) -> list[dict]:
    """Many files in one folder with the same finding (a whole miner download, an unzipped project) are ONE alert, not forty."""
    buckets: dict[tuple, list[dict]] = {}
    for f in findings:
        buckets.setdefault((f["sev"], f["reason"], os.path.dirname(f["path"])), []).append(f)
    out = []
    for (sev, reason, folder), items in buckets.items():
        if len(items) >= min_group:
            out.append({"sev": sev, "path": folder, "reason": f"{reason} - {len(items)} files in this folder (e.g. {os.path.basename(items[0]['path'])})"})
        else:
            out += items
    return out


class FileScanner:
    def __init__(self, cfg, db):
        self.cfg, self.db = cfg, db
        db.script("""CREATE TABLE IF NOT EXISTS integrity(path TEXT PRIMARY KEY, sha256 TEXT, mode INTEGER, uid INTEGER, ts REAL);""")
        self.ioc_file = paths.file("iocs.txt")

    def _iocs(self) -> set[str]:
        try:
            return {l.strip().lower().split()[0] for l in self.ioc_file.read_text(encoding="utf-8").splitlines()
                    if l.strip() and not l.startswith("#")}
        except OSError:
            return set()

    # ------------------------------------------------------------ main scan
    def scan(self, targets: list[str] | None = None, max_files: int = 40000, seconds: float = 60) -> list[dict]:
        targets = [os.path.expanduser(t) for t in (targets or self.cfg.get("security.scan_paths", []))]
        iocs, findings = self._iocs(), []
        deadline, seen = time.time() + seconds, 0
        home = str(Path.home())
        home_n = os.path.normcase(home)

        def add(sev, path, reason):
            findings.append({"sev": sev, "path": path, "reason": reason})

        for root in dict.fromkeys(targets):
            depth0 = root.rstrip("/").count("/")
            for dp, dirs, files in os.walk(root, followlinks=False):
                in_temp = os.path.normcase(dp).startswith(TEMP_ROOTS)
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not os.path.join(dp, d).startswith(("/proc", "/sys"))]
                if "pacman_ai" in dirs:                            # a copy of this app's own source (its security code names the very things it looks for)
                    dirs[:] = []
                    continue
                if root == home and dp.count("/") - depth0 >= 3 and not in_temp:
                    dirs[:] = []                                   # keep the home scan shallow
                for name in files:
                    seen += 1
                    if seen > max_files or time.time() > deadline:
                        return group_findings(findings)
                    path = os.path.join(dp, name)
                    try:
                        st = os.lstat(path)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    is_exec = bool(st.st_mode & 0o111)
                    ext = os.path.splitext(name)[1].lower()
                    head = b""
                    if st.st_size < 50_000_000 and (is_exec or in_temp or ext in SCRIPT_EXT or st.st_size < 1_000_000):
                        try:
                            with open(path, "rb") as f:
                                head = f.read(262144 if (is_exec or in_temp) else 256)
                        except OSError:
                            pass
                    is_elf = head[:4] == b"\x7fELF"
                    if EICAR in head[:200]:
                        add("high", path, "EICAR antivirus test file (harmless test signature)")
                    if DOUBLE_EXT.search(name):
                        add("high", path, "deceptive double file extension")
                    if in_temp and is_elf:
                        add("high", path, "ELF binary in a temporary directory")
                    elif in_temp and is_exec:
                        # Windows temp folders are full of installers and updaters (RobloxPlayerInstaller.exe, setup.exe): low.
                        # Anything else that runs from temp stays medium.
                        inst = re.search(r"(?:setup|install|installer|update|updater|unins|bootstrap|launcher|vc_redist|dotnet|msi)", name, re.I)
                        add("low" if inst else "medium", path, "executable file in a temporary directory")
                    elif is_elf and path.startswith((home + "/Downloads", home + "/Desktop")) and is_exec:
                        add("low", path, "executable binary in Downloads/Desktop")
                    if is_elf and (in_temp or os.path.normcase(path).startswith(home_n)) and len(head) > 20000 and entropy(head) > 7.4:
                        add("medium", path, f"high-entropy binary (possibly packed/encrypted, entropy {entropy(head):.1f})")
                    if name.startswith(".") and is_exec and in_temp:
                        add("high", path, "hidden executable in a temporary directory")
                    if (ext in SCRIPT_EXT or (is_exec and not is_elf)) and st.st_size < 300_000 and (in_temp or os.path.normcase(path).startswith(home_n)):
                        try:
                            text = open(path, errors="ignore", encoding="utf-8").read()
                        except OSError:
                            text = ""
                        for rx, why in SCRIPT_BAD:
                            if rx.search(text):
                                low = (not in_temp) and why == "references crypto-mining" and ext in (".bat", ".cmd", ".ps1", ".sh")      # someone's own miner launcher
                                add("high" if in_temp else ("low" if low else "medium"), path, f"script {why}")
                                break
                    if iocs and (is_exec or in_temp or ext in SCRIPT_EXT):
                        digest = _sha256(path)
                        if digest and digest in iocs:
                            add("high", path, "matches a hash on your IOC list")
        return group_findings(findings)

    # ------------------------------------------------------------ permissions
    def suid_scan(self, roots=("/usr", "/bin", "/sbin", "/opt", "/home", "/tmp", "/var", "/srv"), seconds: float = 45) -> list[dict]:
        # POSIX SUID/SGID permission bits have no equivalent Windows security meaning.
        if os.name == "nt":
            return []
        out, deadline = [], time.time() + seconds
        for root in roots:
            if not os.path.isdir(root):
                continue
            dev0 = os.stat(root).st_dev
            for dp, dirs, files in os.walk(root, followlinks=False):
                try:
                    if os.stat(dp).st_dev != dev0:
                        dirs[:] = []
                        continue
                except OSError:
                    continue
                if time.time() > deadline:
                    return out
                for n in files:
                    p = os.path.join(dp, n)
                    try:
                        st = os.lstat(p)
                    except OSError:
                        continue
                    if stat.S_ISREG(st.st_mode) and st.st_mode & (stat.S_ISUID | stat.S_ISGID) and st.st_mode & 0o111:
                        if n not in KNOWN_SUID:
                            risky = p.startswith(("/home", "/tmp", "/var", "/opt", "/srv"))
                            out.append({"sev": "high" if risky else "medium", "path": p,
                                        "reason": f"unrecognised {'SUID' if st.st_mode & stat.S_ISUID else 'SGID'} binary"})
        return out

    def world_writable(self, roots=("/etc", "/usr/local", "/opt"), limit: int = 30) -> list[dict]:
        # POSIX "other write" bits are not a Windows ACL audit.
        if os.name == "nt":
            return []
        out = []
        for root in roots:
            for dp, dirs, files in os.walk(root, followlinks=False):
                for n in files + dirs:
                    p = os.path.join(dp, n)
                    try:
                        st = os.lstat(p)
                    except OSError:
                        continue
                    if stat.S_ISLNK(st.st_mode) or not (st.st_mode & stat.S_IWOTH):
                        continue
                    if stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX:
                        continue
                    out.append({"sev": "high" if p.startswith("/etc") else "medium", "path": p, "reason": "world-writable in a system location"})
                    if len(out) >= limit:
                        return out
        return out

    # ------------------------------------------------------------ integrity
    def integrity_baseline(self, files: list[str] | None = None) -> int:
        n = 0
        for f in files or critical_files():
            p = os.path.expanduser(f)
            digest = _sha256(p)
            try:
                st = os.stat(p)
            except OSError:
                self.db.run("DELETE FROM integrity WHERE path=?", (f,))
                continue
            self.db.run("INSERT OR REPLACE INTO integrity(path, sha256, mode, uid, ts) VALUES (?,?,?,?,?)",
                        (f, digest or "unreadable", st.st_mode & 0o7777, st.st_uid, time.time()))
            n += 1
        return n

    def integrity_check(self) -> list[dict]:
        rows = {r["path"]: r for r in self.db.query("SELECT * FROM integrity")}
        if not rows:
            self.integrity_baseline()
            return []
        out = []
        for f in critical_files():
            p = os.path.expanduser(f)
            old = rows.get(f)
            exists = os.path.exists(p)
            sev = "high" if os.path.normcase(f) in high_impact_files() else "medium"
            if old is None:
                if exists:
                    out.append({"sev": sev, "path": f, "reason": "new critical file appeared since the baseline"})
                continue
            if not exists:
                out.append({"sev": sev, "path": f, "reason": "critical file was removed"})
                continue
            digest = _sha256(p)
            st = os.stat(p)
            if digest and old["sha256"] != "unreadable" and digest != old["sha256"]:
                out.append({"sev": sev, "path": f, "reason": "contents changed since the baseline"})
            if (st.st_mode & 0o7777) != old["mode"]:
                out.append({"sev": sev, "path": f, "reason": f"permissions changed ({oct(old['mode'])} -> {oct(st.st_mode & 0o7777)})"})
        if os.name != "nt":
            try:
                if os.path.getsize("/etc/ld.so.preload") > 0:
                    out.append({"sev": "high", "path": "/etc/ld.so.preload", "reason": "ld.so.preload is non-empty (a common rootkit hook)"})
            except OSError:
                pass
        return out

    # ------------------------------------------------------------ ClamAV
    @staticmethod
    def clamav(targets: list[str], timeout: float = 600) -> list[dict]:
        if not shutil.which("clamscan"):
            hint = "install ClamAV for Windows and add clamscan.exe to PATH" if os.name == "nt" else "sudo apt install clamav && sudo freshclam"
            raise RuntimeError("ClamAV isn't installed (" + hint + ")")
        try:
            r = subprocess.run(["clamscan", "-r", "--infected", "--no-summary"] + [os.path.expanduser(t) for t in targets],
                               capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError("ClamAV scan timed out - scan a smaller folder")
        return [{"sev": "high", "path": l.rsplit(":", 1)[0], "reason": "ClamAV: " + l.rsplit(":", 1)[1].replace("FOUND", "").strip()}
                for l in r.stdout.splitlines() if l.endswith("FOUND")]


def format_findings(findings: list[dict], limit: int = 40) -> str:
    if not findings:
        return "Nothing suspicious found."
    order = {"high": 0, "medium": 1, "low": 2}
    findings = sorted(findings, key=lambda f: (order.get(f["sev"], 3), f["path"]))
    lines = [f"[{f['sev'].upper():6}] {f['path']}  - {f['reason']}" for f in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"...and {len(findings) - limit} more")
    return "\n".join(lines)

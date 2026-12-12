"""Suspicious-file detection and integrity monitoring (Windows).

Checks: programs in Temp folders, programs disguised as documents/pictures, deceptive double extensions, hidden programs in
Temp, malware-style PowerShell/batch/script content (download-and-run, encoded commands, Defender exclusions, shadow-copy
deletion, Run-key persistence, LOLBin downloads), the EICAR test file, hashes from your own IOC list (iocs.txt in Pakman's
data folder), and tamper detection on the hosts file, SSH trust files and PowerShell profiles. Optionally hands deep
scanning to ClamAV if it is installed. Microsoft Defender remains the real-time scanner; this never deletes anything.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

from .. import paths

def _temp_roots() -> tuple:
    """The Windows Temp folders (%TEMP%, %TMP%, Windows\\Temp) in both their short (RUNNER~1) and long spellings."""
    import tempfile
    roots: set[str] = set()
    sysroot = os.environ.get("SystemRoot", "")
    cands = [tempfile.gettempdir(), os.environ.get("TEMP", ""), os.environ.get("TMP", ""), os.path.join(sysroot, "Temp") if sysroot else ""]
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
DOUBLE_EXT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|jpe?g|png|gif|txt|mp3|mp4|zip|rar|csv)\.(exe|sh|bat|cmd|scr|js|vbs|py|elf|bin|run|com|jar)$", re.I)
_PS = r"(?:powershell|pwsh)(?:\.exe)?"
SCRIPT_BAD = [                    # first match wins; order = most specific first
    (re.compile(r"(?i)(?:\b(?:iex|invoke-expression)\b[^\n]{0,200}(?:downloadstring|downloaddata|invoke-webrequest|invoke-restmethod|\biwr\b|\birm\b|net\.webclient)"
                r"|(?:downloadstring|invoke-webrequest|invoke-restmethod|\biwr\b|\birm\b)[^\n]{0,200}\|\s*(?:iex|invoke-expression)\b)"), "downloads code and runs it straight away"),
    (re.compile(r"(?i)" + _PS + r"[^\n]{0,80}\s-(?:e|ec|enc|encodedcommand)\s+[A-Za-z0-9+/=]{40,}"), "runs a hidden base64-encoded PowerShell command"),
    (re.compile(r"(?i)frombase64string[^\n]{0,300}(?:\biex\b|invoke-expression|\[reflection\.assembly\]::load)|exec\(\s*base64\.b64decode|eval\(\s*base64_decode|eval\(\s*atob\("),
     "executes base64-decoded code"),
    (re.compile(r"(?i)(?:add|set)-mppreference[^\n]*(?:exclusion|disablerealtimemonitoring|disableioavprotection|disablebehaviormonitoring)"),
     "turns off or bypasses Microsoft Defender"),
    (re.compile(r"(?i)vssadmin(?:\.exe)?\s+delete\s+shadows|wbadmin(?:\.exe)?\s+delete\s+catalog|bcdedit(?:\.exe)?[^\n]*recoveryenabled\s+no"),
     "deletes Windows backups / recovery (ransomware pattern)"),
    (re.compile(r"(?i)net\.sockets\.tcpclient[^\n]{0,400}getstream|\bnc(?:at)?(?:\.exe)?\b[^\n]*\s-e\s+\S*(?:cmd|powershell)"), "opens a remote shell (reverse-shell pattern)"),
    (re.compile(r"(?i)certutil(?:\.exe)?\s[^\n]*-urlcache|bitsadmin(?:\.exe)?\s+/transfer|mshta(?:\.exe)?\s+(?:https?:|vbscript:|javascript:)"),
     "downloads or runs code through a Windows built-in tool (a common malware trick)"),
    (re.compile(r"(?i)(?:reg(?:\.exe)?\s+add|new-itemproperty|set-itemproperty)[^\n]*\\currentversion\\run(?:once)?\b"), "adds a program to Windows startup (Run key)"),
    (re.compile(r"stratum\+tcp://|xmrig|--donate-level"), "references crypto-mining"),
    (re.compile(r"\.ssh[\\/]authorized_keys"), "touches SSH authorized_keys"),
]
SCRIPT_EXT = {".ps1", ".psm1", ".bat", ".cmd", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".py", ".php"}
EXEC_EXT = {".exe", ".com", ".scr", ".pif", ".msi", ".bat", ".cmd"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".cache", ".venv", "venv", ".cargo", ".rustup", ".npm", ".pyenv", ".nvm"}


def critical_files(environ: dict | None = None, home: str | None = None) -> list[str]:
    """Windows files whose unexpected change matters (hosts file, SSH trust, PowerShell profiles)."""
    import ntpath
    env = os.environ if environ is None else environ
    user_home = home or env.get("USERPROFILE") or str(Path.home())
    windows = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return [
        ntpath.join(windows, "System32", "drivers", "etc", "hosts"),
        ntpath.join(user_home, ".ssh", "authorized_keys"),
        ntpath.join(user_home, ".ssh", "config"),
        ntpath.join(user_home, "Documents", "PowerShell", "Microsoft.PowerShell_profile.ps1"),
        ntpath.join(user_home, "Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1"),
    ]


def high_impact_files(environ: dict | None = None, home: str | None = None) -> set[str]:
    """Files whose unexpected modification/removal should be raised as high severity."""
    import ntpath
    env = os.environ if environ is None else environ
    user_home = home or env.get("USERPROFILE") or str(Path.home())
    windows = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
    return {
        ntpath.normcase(ntpath.join(windows, "System32", "drivers", "etc", "hosts")),
        ntpath.normcase(ntpath.join(user_home, ".ssh", "authorized_keys")),
    }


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
            depth0 = root.rstrip("\\/").count(os.sep)
            for dp, dirs, files in os.walk(root, followlinks=False):
                in_temp = os.path.normcase(dp).startswith(TEMP_ROOTS)
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
                if "pacman_ai" in dirs:                            # a copy of this app's own source (its security code names the very things it looks for)
                    dirs[:] = []
                    continue
                if root == home and dp.count(os.sep) - depth0 >= 3 and not in_temp:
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
                    ext = os.path.splitext(name)[1].lower()
                    is_exec = ext in EXEC_EXT
                    hidden = bool(getattr(st, "st_file_attributes", 0) & 0x2)      # FILE_ATTRIBUTE_HIDDEN
                    head = b""
                    if st.st_size < 50_000_000 and (is_exec or in_temp or ext in SCRIPT_EXT or st.st_size < 1_000_000):
                        try:
                            with open(path, "rb") as f:
                                head = f.read(262144 if (is_exec or in_temp) else 256)
                        except OSError:
                            pass
                    if EICAR in head[:200]:
                        add("high", path, "EICAR antivirus test file (harmless test signature)")
                    if DOUBLE_EXT.search(name):
                        add("high", path, "deceptive double file extension")
                    if in_temp and is_exec:
                        # Windows temp folders are full of installers and updaters (RobloxPlayerInstaller.exe, setup.exe): low.
                        # Anything else that runs from temp stays medium.
                        inst = re.search(r"(?:setup|install|installer|update|updater|unins|bootstrap|launcher|vc_redist|dotnet|msi)", name, re.I)
                        add("low" if inst else "medium", path, "executable file in a temporary directory")
                    elif in_temp and head[:2] == b"MZ" and ext in {".txt", ".jpg", ".jpeg", ".png", ".gif", ".pdf", ".doc", ".docx", ".mp3", ".mp4"}:
                        add("high", path, f"a Windows program disguised as a {ext} file")
                    if hidden and is_exec and in_temp:
                        add("high", path, "hidden executable in a temporary directory")
                    if ext in SCRIPT_EXT and st.st_size < 300_000 and (in_temp or os.path.normcase(path).startswith(home_n)):
                        try:
                            text = open(path, errors="ignore", encoding="utf-8").read()
                        except OSError:
                            text = ""
                        for rx, why in SCRIPT_BAD:
                            if rx.search(text):
                                low = (not in_temp) and why == "references crypto-mining" and ext in (".bat", ".cmd", ".ps1")      # someone's own miner launcher
                                add("high" if in_temp else ("low" if low else "medium"), path, f"script {why}")
                                break
                    if iocs and (is_exec or in_temp or ext in SCRIPT_EXT):
                        digest = _sha256(path)
                        if digest and digest in iocs:
                            add("high", path, "matches a hash on your IOC list")
        return group_findings(findings)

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
                out.append({"sev": sev, "path": f, "reason": "read-only flag changed since the baseline"})
        return out

    # ------------------------------------------------------------ ClamAV
    @staticmethod
    def clamav(targets: list[str], timeout: float = 600) -> list[dict]:
        if not shutil.which("clamscan"):
            hint = "install ClamAV for Windows and add clamscan.exe to PATH (Microsoft Defender already scans in real time)"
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

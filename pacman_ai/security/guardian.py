"""Guardian - the single checkpoint every tool call passes through.

Risk levels:  0 read-only | 1 low | 2 medium | 3 HIGH (always asks) | 4 CRITICAL (always denied)

The command classifier is defence-in-depth, not a sandbox: it exists so that an LLM mistake (or a
prompt-injection hidden in a web page) can't silently do something destructive. The real guarantees are
the approval step, the taint rule (actions that follow untrusted web content always ask), the emergency
stop, and the tamper-evident audit trail.
"""
from __future__ import annotations

import os
import re
import shlex
import threading
from dataclasses import dataclass
from pathlib import Path

from .. import paths

# ---------------------------------------------------------------- command classification

_READONLY = {
    "ls", "cat", "pwd", "whoami", "id", "uname", "date", "df", "du", "free", "uptime", "ps", "head", "tail",
    "wc", "grep", "egrep", "fgrep", "rg", "echo", "which", "whereis", "type", "hostname", "ip", "ss", "lsblk",
    "lscpu", "lsusb", "lspci", "stat", "file", "tree", "sort", "uniq", "cut", "tr", "diff", "cmp", "basename",
    "dirname", "realpath", "readlink", "lsof", "netstat", "dmesg", "journalctl", "uptime", "nproc", "arch",
    "printf", "true", "false", "test", "[", "sleep", "md5sum", "sha256sum", "sha1sum", "less", "more", "jq",
    "python3", "python", "node", "ping", "dig", "nslookup", "host", "traceroute", "pip", "pip3", "sensors",
    "nvidia-smi", "lsmod", "env_", "history_", "man", "help", "cal", "bc", "seq", "xxd", "strings", "nl", "column",
    "cd", "pushd", "popd", "wait", "exit",
}
_LOWWRITE = {"touch", "mkdir", "cp", "ln", "tee_"}
_ALWAYS_HIGH = {
    "sudo", "su", "doas", "pkexec", "rm", "shred", "kill", "pkill", "killall", "chmod", "chown", "chgrp",
    "passwd", "useradd", "userdel", "usermod", "groupadd", "groupdel", "crontab", "at", "visudo", "mount", "umount",
    "shutdown", "reboot", "poweroff", "halt", "init", "telinit", "iptables", "ip6tables", "nft", "ufw",
    "firewall-cmd", "fdisk", "parted", "sfdisk", "gdisk", "swapoff", "modprobe", "insmod", "rmmod", "sysctl",
    "eval", "exec", "dpkg", "update-alternatives", "setcap", "chattr", "visudo", "useradd", "adduser", "deluser",
}
_OFFENSIVE = {
    "nmap", "masscan", "hydra", "sqlmap", "msfconsole", "msfvenom", "john", "hashcat", "aircrack-ng", "airmon-ng",
    "aireplay-ng", "airodump-ng", "wifite", "nikto", "gobuster", "ffuf", "dirb", "responder", "bettercap",
    "ettercap", "mitmproxy", "crackmapexec", "netexec", "enum4linux", "wpscan", "medusa", "patator", "hping3",
    "arpspoof", "macchanger", "reaver", "bully", "beef-xss", "setoolkit", "evil-winrm", "impacket-secretsdump",
}
_PKG = {"winget", "choco", "scoop", "msiexec", "apt", "apt-get", "aptitude", "snap", "flatpak", "gem", "cargo", "pipx", "npm", "yarn", "pnpm", "go",
        "pip", "pip3", "conda", "brew"}
_PKG_VERBS = {"install", "remove", "purge", "upgrade", "full-upgrade", "dist-upgrade", "uninstall", "autoremove",
              "update", "add", "-u", "--upgrade"}
_SENSITIVE = [re.compile(p) for p in (
    r"/etc/shadow", r"/etc/gshadow", r"\.ssh/(id_|authorized_keys)", r"\.gnupg", r"\.pacman/(vault|audit|config)",
    r"\.aws/credentials", r"\.config/gcloud", r"\.netrc", r"\.kube/config", r"\.docker/config\.json",
    r"(?i)/pakman?/(vault\.enc|audit\.log|config\.json)", r"(?i)/pacman/(vault\.enc|audit\.log|config\.json)",
)]


def _slashes(s: str) -> str:
    """Windows paths use backslashes; the patterns above are written with forward slashes."""
    return str(s).replace("\\", "/")

_CRITICAL_RE = [
    (re.compile(r":\(\)\s*\{.*:\s*\|\s*:.*\}"), "fork bomb"),
    (re.compile(r"\bmkfs(\.\w+)?\b"), "formats a filesystem"),
    (re.compile(r"\bdd\b[^|;&]*\bof=/dev/(sd|nvme|mmcblk|hd|vd|xvd)"), "overwrites a disk device"),
    (re.compile(r">\s*/dev/(sd|nvme|mmcblk|hd|vd)"), "writes straight to a disk device"),
    (re.compile(r"\bwipefs\b|\bcryptsetup\s+luksFormat\b"), "wipes or reformats a disk"),
    (re.compile(r"\bchmod\s+(-\w+\s+)*[0-7]*777\s+/(\s|$)"), "opens permissions on the whole system"),
    (re.compile(r"\bmv\s+(-\w+\s+)*(/|~|\$HOME)\s+/dev/null"), "moves the filesystem to /dev/null"),
]
_DANGEROUS_RM_TARGETS = {"/", "/*", "~", "~/", "~/*", "$HOME", "$HOME/", "/home", "/home/", "/etc", "/usr", "/boot",
                         "/var", "/bin", "/sbin", "/lib", "/lib64", "/root", "/opt", "/*.*", ".", "..", "*"}
_PIPE_SHELL = re.compile(r"\|\s*(sudo\s+)?(env\s+)?(ba|z|da|k)?sh\b|\|\s*(sudo\s+)?(python3?|perl|ruby|node)\b")
_SHELL_C = re.compile(r"^(ba|z|da|k)?sh$")
_SYSTEM_PREFIXES = ("/etc/", "/boot/", "/usr/", "/bin/", "/sbin/", "/lib", "/var/lib/", "/root/", "/proc/", "/sys/")


def _same_or_under(path: str, root: str) -> bool:
    """path is root or inside it (works with / and \\ separators, and ignores case on Windows)."""
    a, b = os.path.normcase(path), os.path.normcase(root).rstrip("/\\")
    return a == b or a.startswith(b + os.sep) or a.startswith(b + "/")


def _split_segments(cmd: str) -> list[str]:
    segs, buf, q, i = [], [], None, 0
    while i < len(cmd):
        c = cmd[i]
        if q:
            buf.append(c)
            if c == q:
                q = None
            elif c == "\\" and q == '"' and i + 1 < len(cmd):
                buf.append(cmd[i + 1])
                i += 1
        elif c in "'\"":
            q = c
            buf.append(c)
        elif c == "\\" and i + 1 < len(cmd):
            buf.extend([c, cmd[i + 1]])
            i += 1
        elif c in ";\n":
            segs.append("".join(buf))
            buf = []
        elif c in "&|":
            prev = cmd[i - 1] if i else ""
            nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
            if c == "&" and (prev in "><" or nxt == ">"):
                buf.append(c)
            else:
                if nxt == c:
                    i += 1
                segs.append("".join(buf))
                buf = []
        else:
            buf.append(c)
        i += 1
    segs.append("".join(buf))
    return [s.strip() for s in segs if s.strip()]


def classify_command(cmd: str, protected: list[str] | None = None, _depth: int = 0) -> tuple[int, str]:
    """Return (risk level, reason) for a shell command line."""
    protected = protected or []
    cmd = cmd.strip()
    if not cmd:
        return 0, "empty command"
    for rx, why in _CRITICAL_RE:
        if rx.search(cmd):
            return 4, why
    level, reason = 0, "read-only command"

    def bump(l: int, why: str):
        nonlocal level, reason
        if l > level:
            level, reason = l, why

    if _PIPE_SHELL.search(cmd):
        bump(3, "pipes content into a shell/interpreter")
    for seg in _split_segments(cmd):
        try:
            toks = shlex.split(seg, posix=True)
        except ValueError:
            bump(2, "could not parse command safely")
            continue
        while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            toks.pop(0)
        if not toks:
            continue
        base = os.path.basename(toks[0])
        args = toks[1:]
        if re.search(r"\$\(|`", seg):
            bump(2, "uses command substitution")
        # redirections
        for idx, t in enumerate(toks):
            m = re.match(r"^\d?>>?(.*)$", t)
            if m:
                target = m.group(1) or (toks[idx + 1] if idx + 1 < len(toks) else "")
                tgt = os.path.expanduser(target)
                if target.startswith("&") or tgt == "/dev/null":
                    continue
                if (any(tgt.startswith(os.path.expanduser(p)) for p in protected)
                        or tgt.startswith(_SYSTEM_PREFIXES) or tgt.startswith("/dev/")):
                    bump(3, f"writes to protected location {target}")
                else:
                    bump(2, "redirects output into a file")
        if any(rx.search(_slashes(t)) for t in toks for rx in _SENSITIVE):
            bump(3, "touches a credentials / secret file")
        if base == "rm" or base == "unlink":
            flags = "".join(a for a in args if a.startswith("-"))
            targets = [a for a in args if not a.startswith("-")]
            if ("r" in flags or "R" in flags or "--recursive" in args) and any(t in _DANGEROUS_RM_TARGETS for t in targets):
                return 4, "recursive delete of a system or home directory"
            bump(3, "deletes files")
        elif base in _ALWAYS_HIGH:
            bump(3, f"'{base}' changes the system or runs with privileges")
        elif base in _OFFENSIVE:
            bump(3, f"'{base}' is an offensive-security tool - confirm you are authorised to target this host/network")
        elif base in _PKG and any(a in _PKG_VERBS for a in args[:3]):
            bump(3, f"'{base}' installs/removes software")
        elif base == "systemctl" and any(a in {"stop", "disable", "mask", "restart", "start", "enable", "daemon-reload", "kill"} for a in args):
            bump(3, "changes a system service")
        elif base == "service":
            bump(3, "changes a system service")
        elif base in ("nc", "ncat", "netcat", "socat") and any(a in ("-e", "-c", "exec:", "EXEC:") or a.lower().startswith("exec") for a in args):
            bump(3, "network shell (possible reverse shell)")
        elif base == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok") for a in args):
            bump(3, "find with delete/exec")
        elif base == "git":
            sub = next((a for a in args if not a.startswith("-")), "")
            if sub == "push" or (sub in ("reset", "clean", "rebase") and any(a in ("--hard", "-f", "-fd", "-fdx") or a.startswith("-f") for a in args)):
                bump(3, "git operation that rewrites history or pushes")
            elif sub in ("status", "log", "diff", "show", "branch", "remote", "rev-parse", "ls-files", "blame", "describe"):
                pass
            else:
                bump(2, f"git {sub}")
        elif base in ("docker", "podman"):
            bump(3 if "--privileged" in args or "-v" in args and "/:/" in " ".join(args) else 2, "container command")
        elif _SHELL_C.match(base) and "-c" in args:
            i = args.index("-c")
            if i + 1 < len(args) and _depth < 3:
                l, w = classify_command(args[i + 1], protected, _depth + 1)
                bump(max(l, 2), f"nested shell: {w}")
        elif base in ("xargs", "env", "nohup", "timeout", "watch", "time", "nice", "ionice", "stdbuf", "setsid"):
            inner = " ".join(shlex.quote(a) for a in args if not re.match(r"^-?[\d.]+[smhd]?$", a) and not a.startswith("-"))
            if inner and _depth < 3:
                l, w = classify_command(inner, protected, _depth + 1)
                bump(max(l, 2), f"wrapped command: {w}")
            else:
                bump(2, f"'{base}' wrapper")
        elif base in ("ssh", "scp", "sftp", "rsync", "ftp", "telnet", "curl", "wget", "aria2c"):
            if base in ("curl", "wget") and any(a in ("-T", "--upload-file", "-d", "--data", "--data-binary", "-F", "--post-data", "--post-file") for a in args):
                bump(3, "uploads data to a remote host")
            else:
                bump(2, "network transfer")
        elif base in ("python3", "python", "node", "perl", "ruby", "php") and any(a in ("-c", "-e", "-r") for a in args):
            bump(2, f"inline {base} code")
        elif base in ("pip", "pip3", "python3", "python", "node"):
            pass  # --version style usage; installs handled above
        elif base in _LOWWRITE:
            bump(1, f"'{base}' creates/copies files")
        elif base in _READONLY:
            pass
        else:
            bump(2, f"runs '{base}'")
    return level, reason


# ---------------------------------------------------------------- guardian

@dataclass
class Decision:
    verdict: str   # allow | ask | deny
    level: int
    reason: str


_AUTONOMY_ALLOW = {"cautious": 0, "balanced": 1, "autonomous": 2}


_SAFE_OK = frozenset({"estop.trigger", "estop.status", "mode.set", "mode.status", "pacman.quit", "speed.report"})


class Guardian:
    def __init__(self, cfg, audit, bus, permissions, tracker):
        self.cfg, self.audit, self.bus, self.permissions, self.tracker = cfg, audit, bus, permissions, tracker
        self.flag = paths.file("ESTOP")
        self._estop_mem_only = False
        self._estop = threading.Event()
        if self.flag.exists():
            self._estop.set()

    # ---- emergency stop
    @property
    def estopped(self) -> bool:
        # the flag file is the shared truth, so `resume` from another process re-enables a running daemon;
        # the in-memory flag only matters when the file could not be written
        if self._estop_mem_only:
            return True
        return self.flag.exists()

    def emergency_stop(self, reason: str = "manual") -> int:
        self._estop.set()
        try:
            self.flag.write_text(f"{reason}\n", encoding="utf-8")
            self._estop_mem_only = False
        except OSError:
            self._estop_mem_only = True
        killed = self.tracker.kill_all()
        self.audit.log("emergency_stop", reason=reason, killed_processes=killed)
        self.bus.publish("estop", reason=reason, killed=killed)
        return killed

    def resume(self) -> None:
        self._estop.clear()
        self._estop_mem_only = False
        try:
            self.flag.unlink()
        except FileNotFoundError:
            pass
        self.audit.log("resume")
        self.bus.publish("resume")

    # ---- paths
    def _protected(self) -> list[str]:
        return [os.path.expanduser(p) for p in self.cfg.get("security.protected_paths", [])]

    def _roots(self) -> list[str]:
        return [os.path.realpath(os.path.expanduser(p)) for p in self.cfg.get("security.fs_roots", [])]

    def path_risk(self, path: str, write: bool) -> tuple[int, str]:
        """Judged on where the file really is: the path as written AND where Pakman will actually take it ('Documents/x.txt' or
        'D:\\Documents\\x.txt' mean your Documents folder, '~/Desktop' may be in OneDrive) - the stricter answer wins."""
        try:
            from ..paths import user_path
            target = str(user_path(str(path)))
        except Exception:  # noqa: BLE001
            target = str(path)
        first = self._one_path_risk(str(path), write)
        if os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(os.path.expanduser(str(path)))):
            return first
        second = self._one_path_risk(target, write)
        return second if second[0] > first[0] else (first if first[0] > second[0] else second)

    def _one_path_risk(self, path: str, write: bool) -> tuple[int, str]:
        real = os.path.realpath(os.path.expanduser(str(path)))
        if any(rx.search(_slashes(real)) for rx in _SENSITIVE):
            return 3, "secret/credential file"
        for p in self._protected():
            rp = os.path.realpath(p)
            if _same_or_under(real, rp):
                return (3, f"protected location {p}") if write else (1, "protected location (read)")
        inside = any(_same_or_under(real, r) for r in self._roots())
        if write:
            return (1, "inside allowed folders (auto-backup)") if inside else (3, "outside allowed folders")
        return (0, "read") if inside else (1, "read outside allowed folders")

    def command_risk(self, cmd: str) -> tuple[int, str]:
        from ..compat import IS_WIN
        if IS_WIN:
            from .wincmd import classify_windows
            return classify_windows(cmd, self._protected())
        return classify_command(cmd, self._protected())

    # ---- the decision
    def check(self, tool, args: dict, tainted: bool = False) -> Decision:
        if self.estopped and tool.name != "estop.status":
            return Decision("deny", 4, "EMERGENCY STOP is active - run `resume` to re-enable actions")
        risk = tool.risk
        try:
            level, why = risk(args) if callable(risk) else (int(risk), tool.description[:60])
        except Exception as e:  # a broken risk function must fail closed
            level, why = 3, f"could not assess risk ({e})"
        if self.cfg.get("mode.current") == "safe" and level >= 1 and tool.name not in _SAFE_OK:
            return Decision("deny", level, "SAFE MODE is on: only read-only actions run (say 'normal mode' to leave it)")
        pol = self.permissions.policy(tool.name)
        if level >= 4:
            return Decision("deny", level, f"blocked: {why}")
        if pol == "deny":
            return Decision("deny", level, "denied by your permission settings")
        if level >= 3:
            return Decision("ask", level, why)
        if tainted and level >= 2:
            return Decision("ask", level, f"{why} (follows untrusted web content, so confirmation is required)")
        if pol == "allow":
            return Decision("allow", level, why)
        if pol == "ask":
            return Decision("ask", level, why)
        if self.permissions.has_grant(tool.name) and level <= 2:
            return Decision("allow", level, why)
        allow_up_to = _AUTONOMY_ALLOW.get(self.cfg.get("security.autonomy", "balanced"), 1)
        if level <= allow_up_to:
            return Decision("allow", level, why)
        return Decision("ask", level, why)

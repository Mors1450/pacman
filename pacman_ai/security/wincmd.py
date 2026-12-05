"""Risk classification for Windows (PowerShell / cmd) command lines. Same contract as guardian.classify_command: (level, reason).
0 read-only | 3 anything not recognised as read-only (asks you) | 4 destructive or security-weakening (blocked unless you explicitly allow).
Deliberately conservative: an unknown command is never auto-run."""
from __future__ import annotations

import re

CRITICAL = [
    (r"\bformat(-volume)?\b.*\b[a-z]:", "formats a drive"), (r"\bdiskpart\b|\bclear-disk\b|\bremove-partition\b|\bconvert\s+(mbr|gpt)\b", "changes disks or partitions"),
    (r"\bbcdedit\b|\bbootrec\b", "changes the boot configuration"), (r"\bvssadmin\b.*\bdelete\b|\bwbadmin\b.*\bdelete\b|\bwmic\b.*\bshadowcopy\b.*\bdelete\b", "deletes backups / shadow copies"),
    (r"\bcipher\b.*\s/w", "wipes free disk space"), (r"\bwevtutil\b.*\bcl\b|\bclear-eventlog\b|\bremove-eventlog\b", "clears the event logs"),
    (r"\bset-mppreference\b.*disable|\badd-mppreference\b.*exclusion|\bsc\s+(stop|config)\s+windefend\b|\bnetsh\s+advfirewall\b.*\boff\b|\bset-netfirewallprofile\b.*false",
     "weakens Windows security"),
    (r"\bset-executionpolicy\b|\bpowershell\b.*\s-(enc|encodedcommand|ec)\b", "changes script policy / runs hidden encoded code"),
    (r"(iex|invoke-expression)\b.*(downloadstring|invoke-webrequest|iwr|irm|curl|wget)|(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^|]*\|\s*(iex|invoke-expression)",
     "downloads and immediately runs code"),
    (r"\bnet\s+user\b.*\s/add|\bnet\s+localgroup\s+administrators\b|\bnew-localuser\b|\badd-localgroupmember\b", "creates users or admins"),
    (r"\breg\b\s+(delete|add)\s+hk(lm|ey_local_machine)|\bremove-item\b.*\bhklm:|\bset-itemproperty\b.*\bhklm:", "edits system-wide registry"),
    (r"\b(takeown|icacls)\b.*(windows|program files|system32)", "changes ownership/permissions of system folders"),
    (r"\b(stop-computer|restart-computer)\b|\bshutdown\b\s+/[sr]", "shuts down or restarts the PC"),
    (r"(remove-item|\brd\b|\brmdir\b|\bdel\b|\berase\b|\bri\b)\b[^|;&]*(?:[a-z]:\\?\s*$|[a-z]:\\\*|[a-z]:\\windows|[a-z]:\\users\s|[a-z]:\\users\\?\s*$|program files|system32|\\users\\[^\\\s]+\\?\s*$|\$env:(userprofile|windir|systemroot))",
     "deletes a system or home folder"),
]
CRITICAL.append((r"\b(rm|ri|rd|rmdir|del|erase|remove-item)\b[^|;&]*(?:\s-(?:r|rf|fr|recurse|force)\w*|\s/s)\b[^|;&]*(?:\s~/?\s*$|\s~/?\*|\s/\s*$|\s/\*|\s\\\s*$|\$home\b|%userprofile%|\s[a-z]:\\?\s*$)",
                 "recursively deletes the home folder or a drive root"))
CRITICAL = [(re.compile(p, re.I), w) for p, w in CRITICAL]

READ_ONLY_HEAD = {
    "get-childitem", "gci", "dir", "ls", "get-content", "gc", "cat", "type", "get-item", "get-itemproperty", "select-string", "sls", "findstr", "find",
    "get-process", "gps", "ps", "tasklist", "get-service", "get-date", "date", "time", "whoami", "hostname", "systeminfo", "ver", "ipconfig", "get-netipaddress",
    "get-netadapter", "ping", "nslookup", "tracert", "echo", "write-output", "write-host", "pwd", "cd", "set-location", "get-location", "where", "where.exe", "get-command",
    "get-help", "get-computerinfo", "get-ciminstance", "get-wmiobject", "get-volume", "get-disk", "get-psdrive", "nvidia-smi", "netstat", "get-nettcpconnection",
    "measure-object", "select-object", "sort-object", "where-object", "format-table", "format-list", "out-string", "get-filehash", "test-path", "resolve-path",
    "python", "python.exe", "py", "node", "git", "pip", "npm", "ollama", "winget",
}
READ_ONLY_SUB = {"git": {"status", "log", "diff", "show", "branch", "remote", "--version", "rev-parse"}, "pip": {"list", "show", "--version", "freeze"},
                 "npm": {"list", "ls", "--version", "-v"}, "ollama": {"list", "ps", "show", "--version"}, "winget": {"list", "search", "show", "--version"},
                 "python": {"--version", "-v", "-V"}, "python.exe": {"--version", "-V"}, "py": {"--version", "-V"}, "node": {"--version", "-v"}}
WRITES = re.compile(r"(?<![<=-])>>?(?![&=])|\bout-file\b|\bset-content\b|\badd-content\b|\bnew-item\b|\bremove-item\b|\bmove-item\b|\bcopy-item\b|\brename-item\b|\binvoke-\w+|\bstart-process\b|\bsc\.exe\b|\bsetx\b", re.I)


def _segments(cmd: str) -> list[str]:
    return [s.strip() for s in re.split(r"\|\||&&|[;&\n]|\|", cmd) if s.strip()]


def classify_windows(cmd: str, protected: list[str] | None = None) -> tuple[int, str]:
    cmd = (cmd or "").strip()
    if not cmd:
        return 0, "empty command"
    for rx, why in CRITICAL:
        if rx.search(cmd):
            return 4, why
    low = cmd.lower()
    for p in protected or []:
        if p and p.lower().rstrip("\\/") in low:
            return 3, f"touches protected location {p}"
    if re.search(r"\$\(|`|\binvoke-expression\b|\biex\b", cmd, re.I):
        return 3, "builds or evaluates commands dynamically"
    if WRITES.search(cmd):
        return 3, "writes, changes or starts something"
    for seg in _segments(cmd):
        toks = seg.replace('"', " ").replace("'", " ").split()
        head = toks[0].lower().lstrip("&.\\") if toks else ""
        head = head.rsplit("\\", 1)[-1]
        if head not in READ_ONLY_HEAD:
            return 3, f"'{head}' isn't on the read-only list, so it needs your OK"
        subs = READ_ONLY_SUB.get(head)
        if subs is not None and not (len(toks) > 1 and toks[1].lower() in subs):
            return 3, f"'{' '.join(toks[:2])}' isn't a read-only form, so it needs your OK"
    return 0, "read-only command"

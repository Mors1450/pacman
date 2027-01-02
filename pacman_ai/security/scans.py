"""Security check of this Windows PC: a fast, read-only configuration audit with a plain fix for every finding.

One PowerShell query reads (never changes):
  * Microsoft Defender: antivirus on, real-time protection, how old the virus definitions are (or another antivirus registered with
    Windows Security instead),
  * Windows Firewall on/off for the Domain, Private and Public profiles,
  * UAC: on, and whether it still asks before admin changes,
  * Remote Desktop on/off, the built-in Guest account, days since the last Windows update.
Plus open ports from the network monitor, free space on the Windows drive, and Pakman's own vault/audit-log integrity.
`findings()` is pure (tested with fake readings); `read_windows_state()` is the only part that talks to Windows."""
from __future__ import annotations

import json
import re
import os
import shutil
import subprocess
from pathlib import Path

DANGEROUS_PORTS = {23: "telnet", 21: "ftp", 445: "SMB", 3389: "RDP", 5900: "VNC", 3306: "MySQL", 5432: "PostgreSQL",
                   6379: "Redis", 27017: "MongoDB", 9200: "Elasticsearch", 11211: "memcached", 2375: "Docker API"}

_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$o = [ordered]@{}
try { $d = Get-MpComputerStatus; $o.defender = @{ av = [bool]$d.AntivirusEnabled; rtp = [bool]$d.RealTimeProtectionEnabled; sig_days = [int]$d.AntivirusSignatureAge } } catch {}
try { $o.other_av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { $_.displayName }) } catch {}
try { $o.firewall = @(Get-NetFirewallProfile | ForEach-Object { @{ name = [string]$_.Name; on = [bool]$_.Enabled } }) } catch {}
$p = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
if ($p) { $o.uac = @{ lua = [int]$p.EnableLUA; prompt = [int]$p.ConsentPromptBehaviorAdmin } }
$t = Get-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server'
if ($t) { $o.rdp_on = ([int]$t.fDenyTSConnections -eq 0) }
try { $g = Get-LocalUser -Name Guest; $o.guest_on = [bool]$g.Enabled } catch {}
try { $h = Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 1
      if ($h) { $o.update_days = [int]((Get-Date) - $h.InstalledOn).TotalDays } } catch {}
$o | ConvertTo-Json -Depth 4 -Compress
"""


def read_windows_state(timeout: float = 45) -> dict:
    """Ask Windows (read-only). Missing pieces are simply absent; never raises."""
    from ..compat import CREATE_NO_WINDOW
    try:
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _PS], capture_output=True, text=True,
                           timeout=timeout, creationflags=CREATE_NO_WINDOW)
        return json.loads(r.stdout.strip() or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def findings(state: dict, listeners: list[dict] | None = None, disk: tuple[int, int] | None = None, vault=None, audit=None,
             sandbox=None, ssh_dir: Path | None = None) -> list[dict]:
    """Readings -> sorted findings. Pure: everything it needs is passed in."""
    f: list[dict] = []

    def add(sev, area, msg, fix=""):
        f.append({"sev": sev, "area": area, "msg": msg, "fix": fix})

    d = state.get("defender")
    others = [a for a in (state.get("other_av") or []) if a and not re.match(r"^(?:windows|microsoft) defender", str(a).strip().lower())]   # Bitdefender counts
    if d:
        if not d.get("av") and not others:
            add("high", "antivirus", "Microsoft Defender antivirus is off and no other antivirus is registered",
                "Windows Security > Virus & threat protection > turn it on")
        elif d.get("av") and not d.get("rtp"):
            add("high", "antivirus", "Defender real-time protection is off", "Windows Security > Virus & threat protection > Manage settings > Real-time protection")
        if d.get("av") and int(d.get("sig_days") or 0) > 7:
            add("medium", "antivirus", f"virus definitions are {d['sig_days']} days old", "Windows Security > Virus & threat protection > Check for updates")
    elif not others and "defender" not in state and state:
        add("low", "antivirus", "couldn't read the antivirus status", "Open Windows Security and check Virus & threat protection")
    off = [p["name"] for p in (state.get("firewall") or []) if not p.get("on")]
    if off:
        sev = "high" if "Public" in off else "medium"
        add(sev, "firewall", f"Windows Firewall is OFF for: {', '.join(off)}", "Windows Security > Firewall & network protection > turn it on")
    uac = state.get("uac")
    if uac:
        if uac.get("lua") == 0:
            add("high", "uac", "UAC is turned off: any program can make admin changes without asking", "Control Panel > User Accounts > Change User Account Control settings")
        elif uac.get("prompt") == 0:
            add("medium", "uac", "UAC never asks before admin changes", "Control Panel > User Accounts > Change User Account Control settings > raise the slider")
    if state.get("rdp_on"):
        add("info", "remote", "Remote Desktop is ON (others can sign in to this PC remotely)", "Settings > System > Remote Desktop > turn it off if you don't use it")
    if state.get("guest_on"):
        add("medium", "accounts", "the built-in Guest account is enabled", "Computer Management > Local Users > Guest > disable (admin)")
    days = state.get("update_days")
    if isinstance(days, int) and days > 45:
        add("medium" if days > 90 else "low", "updates", f"no Windows update installed for {days} days", "Settings > Windows Update > Check for updates")
    for l in listeners or []:
        if not l.get("exposed"):
            continue
        port = l["lport"]
        if port in DANGEROUS_PORTS:
            add("high" if port not in (445, 3389) else "medium", "network", f"{DANGEROUS_PORTS[port]} (port {port}) is open to the network [{l.get('process', '?')}]",
                "Close the program, or block the port in Windows Firewall")
        elif port > 1024:
            add("low", "network", f"port {port}/{l['proto'][:3]} is open to the network [{l.get('process', '?')}]", "Fine if you know the program; otherwise close it")
    if disk:
        total, free = disk
        if total and free / total < 0.1:
            add("medium", "system", f"the Windows drive is {100 - 100 * free / total:.0f}% full", "Settings > System > Storage > Cleanup recommendations")
    if ssh_dir is not None and (ssh_dir / "authorized_keys").exists():
        n = len([x for x in (ssh_dir / "authorized_keys").read_text(errors="ignore", encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")])
        if n:
            add("info", "ssh-keys", f"{n} SSH key(s) can sign in as you", "Review %USERPROFILE%\\.ssh\\authorized_keys and remove keys you don't recognise")
    if vault is not None and not vault.exists():
        add("low", "pacman", "no credential vault created yet", "Settings > Vault > Create vault")
    if audit is not None:
        ok, _n, msg = audit.verify()
        if not ok:
            add("high", "pacman", f"AUDIT TRAIL TAMPERED: {msg}", "Someone edited Pakman's audit log - investigate")
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    f.sort(key=lambda x: order[x["sev"]])
    return f


def quick_audit(network_monitor=None, vault=None, audit=None, sandbox=None, state: dict | None = None) -> list[dict]:
    state = read_windows_state() if state is None else state
    listeners = []
    if network_monitor is not None:
        try:
            listeners = network_monitor.listeners()
        except Exception:  # noqa: BLE001 - a monitor hiccup must not hide the rest of the audit
            listeners = []
    try:
        du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        disk = (du.total, du.free)
    except OSError:
        disk = None
    return findings(state, listeners, disk, vault, audit, sandbox, Path.home() / ".ssh")


def format_audit(findings_: list[dict]) -> str:
    if not findings_:
        return "Security check: no issues found (Defender, firewall, UAC, Remote Desktop, Guest account, updates, open ports)."
    counts = {s: sum(1 for x in findings_ if x["sev"] == s) for s in ("high", "medium", "low", "info")}
    lines = ["Security check: " + ", ".join(f"{n} {s}" for s, n in counts.items() if n), ""]
    for x in findings_:
        lines.append(f"[{x['sev'].upper():6}] {x['area']}: {x['msg']}")
        if x["fix"]:
            lines.append(f"         fix: {x['fix']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ the firewall on its own: quick and read-only
_FW_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$o = [ordered]@{}
$o.profiles = @(Get-NetFirewallProfile | ForEach-Object { @{ name = [string]$_.Name; on = [bool]($_.Enabled -eq 'True' -or $_.Enabled -eq 1 -or $_.Enabled -eq $true);
                 inbound = [string]$_.DefaultInboundAction; outbound = [string]$_.DefaultOutboundAction } })
$o.networks = @(Get-NetConnectionProfile | ForEach-Object { @{ name = [string]$_.Name; category = [string]$_.NetworkCategory; alias = [string]$_.InterfaceAlias } })
$o | ConvertTo-Json -Depth 4 -Compress
"""


def read_firewall(timeout: float = 25, runner=None) -> dict:
    """Windows Firewall profiles and which profile each connected network uses. Read-only; {} when unavailable."""
    from ..compat import CREATE_NO_WINDOW
    try:
        if runner is not None:
            out = runner(_FW_PS)
        else:
            r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _FW_PS], capture_output=True,
                               text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
            out = r.stdout
        data = json.loads((out or "").strip() or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    for k in ("profiles", "networks"):
        v = data.get(k)
        data[k] = [v] if isinstance(v, dict) else [x for x in (v or []) if isinstance(x, dict)]
    return data


_CATEGORY = {"domainauthenticated": "Domain", "private": "Private", "public": "Public", "0": "Public", "1": "Private", "2": "Domain"}
_ACTION = {"block": "blocks", "allow": "allows", "notconfigured": "blocks", "0": "blocks", "1": "allows", "2": "blocks", "4": "blocks"}


def describe_firewall(data: dict) -> str:
    """Pure. Says first whether the firewall protects the network(s) this PC is on right now."""
    profiles = {str(p.get("name", "")).lower(): p for p in data.get("profiles") or []}
    if not profiles:
        return "I couldn't read Windows Firewall (the firewall service may be stopped or another firewall manages it)."
    lines, active_off = [], []
    for n in data.get("networks") or []:
        prof = _CATEGORY.get(str(n.get("category", "")).replace(" ", "").lower(), "")
        p = profiles.get(prof.lower())
        if p is None:
            continue
        state = "ON" if p.get("on") else "OFF"
        if not p.get("on"):
            active_off.append(n.get("name") or n.get("alias") or prof)
        lines.append(f"Your network '{n.get('name') or n.get('alias')}' uses the {prof} profile: firewall {state}.")
    if not lines:
        lines.append("No connected network was found, so no profile is in use right now.")
    for name in ("domain", "private", "public"):
        p = profiles.get(name)
        if p is None:
            continue
        inbound = _ACTION.get(str(p.get("inbound", "")).replace(" ", "").lower(), "uses its default for")
        lines.append(f"  - {name.capitalize()}: {'on' if p.get('on') else 'OFF'}" + (f", {inbound} unexpected incoming connections" if p.get("on") else ""))
    if active_off:
        lines.insert(0, "Windows Firewall is OFF for the network you're on (" + ", ".join(active_off) + "). Turn it on in Windows Security > "
                        "Firewall & network protection; I didn't change anything.")
    elif all(p.get("on") for p in profiles.values()):
        lines.insert(0, "Windows Firewall is on for every profile.")
    else:
        off = [k.capitalize() for k, p in profiles.items() if not p.get("on")]
        lines.insert(0, f"Windows Firewall protects the network you're on, but it is off for: {', '.join(off)}.")
    return "\n".join(lines)

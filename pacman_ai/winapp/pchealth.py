"""PC health checks that only READ (blueprint 391, 393, 394, 404, 405): battery wear and power plan, Windows services that
failed or important ones that are stopped, and Windows Update status with plain-language fixes for common error codes.

Nothing here changes the system. Starting/stopping a service goes through the existing elevation broker
(winapp/elevate.py) with its own approval; Pakman never edits update policy or the registry from here.
Each check has a pure explain_*() so the wording is tested everywhere, and a gather that runs on Windows."""
from __future__ import annotations

import os
import re
import subprocess

# ------------------------------------------------------------------ battery and power plan
def parse_scheme(text: str) -> str:
    """'Power Scheme GUID: 381b...  (Balanced)' (any language) -> 'Balanced'."""
    m = re.search(r"[0-9a-f]{8}-[0-9a-f-]{27}\s*\(([^)]+)\)", text or "", re.I)
    return m.group(1).strip() if m else ""


def explain_battery(capacity: tuple | None, live: dict | None, plan: str) -> str:
    """capacity = (full, design, cycles) from computer.health.read_battery_capacity (shared with the health forecast)."""
    from ..computer.health import battery_health
    lines = []
    if live:
        lines.append(f"Battery {live['percent']}% ({live['status']}).")
    if capacity:
        lines.append(battery_health(*capacity)["text"])
    elif live:
        lines.append("Windows doesn't report this battery's wear (capacity), so I can't say how worn it is.")
    else:
        lines.append("This PC has no battery (desktop), so there's no battery health to check.")
    if plan:
        tip = (" High/Ultimate performance uses more battery." if live and re.search(r"high|ultimate", plan, re.I) else "")
        lines.append(f"Power plan: {plan}.{tip}")
    return "\n".join(lines)


def battery_report(run=None, runner=None) -> str:
    from ..computer import health, sysinfo
    run = run or subprocess.run
    plan = ""
    try:
        r = run(["powercfg", "/getactivescheme"], capture_output=True, text=True, timeout=20,
                encoding="oem" if os.name == "nt" else None, errors="replace",   # "Höchstleistung", not "H÷chstleistung"
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        plan = parse_scheme(r.stdout or "")
    except (OSError, subprocess.SubprocessError):
        pass
    return explain_battery(health.read_battery_capacity(runner), sysinfo.battery(), plan)


# ------------------------------------------------------------------ services

IMPORTANT = {   # service name -> what breaks when it's not running
    "Audiosrv": "sound", "AudioEndpointBuilder": "sound devices", "Dhcp": "getting an internet address",
    "Dnscache": "looking up websites", "NlaSvc": "knowing you're online", "WlanSvc": "Wi-Fi", "EventLog": "Windows' logs",
    "mpssvc": "Windows Firewall", "Winmgmt": "system information (WMI)", "Spooler": "printing", "Schedule": "scheduled tasks",
    "BFE": "the firewall engine", "CryptSvc": "certificates and updates", "Themes": "the normal look of Windows",
}
BENIGN_EXIT = {0, 1077}     # 1077 = not started since boot (trigger-start services), not a failure

SERVICES_PS = r"""
$all = @(Get-CimInstance Win32_Service | ForEach-Object { @{ name = [string]$_.Name; display = [string]$_.DisplayName;
  state = [string]$_.State; mode = [string]$_.StartMode; exit = [int]$_.ExitCode; delayed = [bool]$_.DelayedAutoStart } })
@{ services = $all } | ConvertTo-Json -Compress -Depth 3
"""


def explain_services(services: list[dict], query: str = "") -> str:
    if query:
        q = query.lower().strip()
        hits = [s for s in services if q in (s.get("name") or "").lower() or q in (s.get("display") or "").lower()][:8]
        if not hits:
            return f"No Windows service matches '{query}'."
        return "\n".join(f"{s['display']} ({s['name']}): {s['state'].lower()}, starts {s['mode'].lower()}"
                         + (f", last exit code {s['exit']}" if s.get("exit") not in BENIGN_EXIT else "") for s in hits)
    failed = [s for s in services if s.get("mode") == "Auto" and s.get("state") != "Running" and s.get("exit") not in BENIGN_EXIT]
    stopped = [s for s in services if s.get("name") in IMPORTANT and s.get("mode") not in ("Disabled",) and s.get("state") != "Running"
               and (s.get("mode") == "Auto" or s.get("name") in ("Audiosrv", "AudioEndpointBuilder", "Dhcp", "Dnscache"))]
    disabled = [s for s in services if s.get("name") in IMPORTANT and s.get("mode") == "Disabled"
                and s.get("name") not in ("Spooler", "WlanSvc", "Themes")]
    if not (failed or stopped or disabled):
        running = sum(1 for s in services if s.get("state") == "Running")
        return f"Windows services look fine: {running} running, no automatic service has failed, and the important ones are on."
    out = ["Windows services:"]
    for s in stopped:
        out.append(f"- {s['display']} ({s['name']}) is NOT running - this breaks {IMPORTANT[s['name']]}.")
    for s in disabled:
        out.append(f"- {s['display']} ({s['name']}) is disabled - {IMPORTANT[s['name']]} won't work until it's set back to Automatic.")
    for s in failed:
        if s in stopped:
            continue
        out.append(f"- {s['display']} ({s['name']}) should start automatically but stopped with error {s['exit']}.")
    out.append("I can restart a service for you with your approval (it needs administrator rights, so Windows will ask too).")
    return "\n".join(out[:16])


def services_report(query: str = "", runner=None) -> str:
    from . import winps
    data = winps.run_json(SERVICES_PS, {}, timeout=60, runner=runner) or {}
    return explain_services(winps.as_list(data.get("services")), query)


# ------------------------------------------------------------------ Windows Update

UPDATE_PS = r"""
$o = @{}
$o.reboot = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
            (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
try { $o.wu_mode = [string](Get-Service wuauserv -ErrorAction Stop).StartType } catch { $o.wu_mode = '' }
try { $p = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings' -ErrorAction Stop).PauseUpdatesExpiryTime
      if ($p) { $o.paused_until = [string]$p } } catch { }
try { $h = Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 1
      if ($h) { $o.last_hotfix = $h.InstalledOn.ToString('yyyy-MM-dd') } } catch { }
$o.history = @()
try {
  $s = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
  $n = $s.GetTotalHistoryCount()
  if ($n -gt 0) { $o.history = @($s.QueryHistory(0, [Math]::Min($n, 40)) | Where-Object { $_.Operation -eq 1 } | ForEach-Object {
      @{ title = [string]$_.Title; date = $_.Date.ToString('yyyy-MM-dd'); result = [int]$_.ResultCode; hresult = ('0x{0:X8}' -f $_.HResult) } }) }
} catch { $o.history_error = $_.Exception.Message }
$o | ConvertTo-Json -Compress -Depth 4
"""

FIXES = {
    "0x80070070": "the drive is too full - free up a few GB (Storage Sense or Disk Cleanup) and retry",
    "0x80070002": "some update files went missing - restart the PC and retry",
    "0x800F0922": "couldn't reach the update servers or the system reserved partition is full - turn off any VPN and retry",
    "0x8024402C": "a network/proxy problem stopped the download - check the internet and any proxy setting",
    "0x80240034": "the download failed - retry on a stable connection",
    "0x800F081F": "Windows' component store is damaged - an administrator can repair it with DISM /RestoreHealth",
    "0x80073712": "Windows' component store is damaged - an administrator can repair it with DISM /RestoreHealth",
    "0x8007000D": "an update file was corrupt - retry; Windows will download it again",
    "0x80070643": "an installer (often the recovery/Defender update) failed - retry; Microsoft sometimes re-releases these",
}


def explain_updates(d: dict, today: str = "") -> str:
    import datetime as dt
    today = today or dt.date.today().isoformat()
    hist = d.get("history") or []
    ok = sorted((h for h in hist if h.get("result") in (2, 3)), key=lambda h: h.get("date", ""), reverse=True)
    bad = [h for h in hist if h.get("result") in (4, 5)]
    newest_ok = max([h["date"] for h in ok] + ([d["last_hotfix"]] if d.get("last_hotfix") else []), default="")
    out = []
    if d.get("wu_mode") == "Disabled":
        out.append("- The Windows Update service is DISABLED, so this PC gets no security updates. Set it back to Manual/Automatic "
                   "(needs administrator rights).")
    if d.get("paused_until"):
        out.append(f"- Updates are paused until {str(d['paused_until'])[:10]}. Settings > Windows Update > Resume to get them sooner.")
    if newest_ok:
        try:
            age = (dt.date.fromisoformat(today) - dt.date.fromisoformat(newest_ok[:10])).days
        except ValueError:
            age = 0
        out.append(f"- Last update installed on {newest_ok[:10]}" + (f" ({age} days ago - that's long; check for updates)." if age > 45 else "."))
    else:
        out.append("- Couldn't find when the last update was installed.")
    if d.get("reboot"):
        out.append("- A restart is waiting to finish installing updates. Restart when it suits you.")
    if bad:
        seen = set()
        for h in sorted(bad, key=lambda h: h.get("date", ""), reverse=True):
            code = str(h.get("hresult") or "").upper().replace("0X", "0x")
            title = re.sub(r"\s+", " ", str(h.get("title") or "an update"))[:90]
            if title in seen:
                continue
            seen.add(title)
            if any(o.get("title") == h.get("title") and o.get("date", "") > h.get("date", "") for o in ok):
                continue                                    # it failed once but installed later - not a problem now
            fix = FIXES.get(code, "")
            out.append(f"- FAILED on {h.get('date', '?')}: {title} (error {code})" + (f" - {fix}." if fix else
                       ". Try Settings > System > Troubleshoot > Other troubleshooters > Windows Update."))
            if len(seen) >= 5:
                break
    good = not bad and not d.get("reboot") and d.get("wu_mode") != "Disabled" and not d.get("paused_until")
    head = "Windows Update looks fine:" if good else "Windows Update:"
    return "\n".join([head] + out)


def updates_report(runner=None) -> str:
    from . import winps
    d = winps.run_json(UPDATE_PS, {}, timeout=90, runner=runner) or {}
    d["history"] = winps.as_list(d.get("history"))
    return explain_updates(d)


# ------------------------------------------------------------------ one health check

def health_check() -> str:
    """'Check my PC's health': every read-only check, each section independent so one failure doesn't hide the rest."""
    parts = []
    for title, fn in (("Updates", updates_report), ("Services", services_report), ("Battery & power", battery_report)):
        try:
            parts.append(f"[{title}]\n{fn()}")
        except Exception as e:  # noqa: BLE001 - report it, keep going
            parts.append(f"[{title}]\nCouldn't check: {type(e).__name__}: {e}")
    try:
        from . import eventlog
        parts.append(f"[Crashes & errors]\n{eventlog.review(7)}")
    except Exception as e:  # noqa: BLE001
        parts.append(f"[Crashes & errors]\nCouldn't check: {type(e).__name__}: {e}")
    return "\n\n".join(parts)

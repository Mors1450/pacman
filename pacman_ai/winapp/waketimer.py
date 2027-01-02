"""Wake this PC from sleep at a set time (blueprint 118 'wake' workflows). A scheduled task in Task Scheduler's \\Pakman\\
folder with 'Wake the computer to run this task' on; its only action is a harmless 'cmd /c exit 0'. Read back after
creating it. Windows also needs 'Allow wake timers' on in the power plan; Pakman reads that setting and says so - it never
changes it. Only tasks in \\Pakman\\ can be listed or cancelled here. No administrator rights are used."""
from __future__ import annotations

import datetime as dt
import re

from . import winps

FOLDER = "\\Pakman\\"

PS_CREATE = r"""
$o = @{ok=$false}
try {
  $at = [datetime]::ParseExact([string]$A.at, 'yyyy-MM-ddTHH:mm', $null)
  $act = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\cmd.exe" -Argument '/c exit 0'
  $trg = New-ScheduledTaskTrigger -Once -At $at
  $set = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
  Register-ScheduledTask -TaskPath ([string]$A.folder) -TaskName ([string]$A.name) -Action $act -Trigger $trg -Settings $set `
    -Description 'Wakes the PC (created by Pakman)' -Force -ErrorAction Stop | Out-Null
  $t = Get-ScheduledTask -TaskPath ([string]$A.folder) -TaskName ([string]$A.name) -ErrorAction Stop
  $o.ok = $true; $o.wake = [bool]$t.Settings.WakeToRun; $o.start = [string]$t.Triggers[0].StartBoundary
} catch { $o.error = $_.Exception.Message }
$o | ConvertTo-Json -Compress -Depth 5
"""

PS_LIST = r"""
$o = @{tasks=@()}
foreach ($t in @(Get-ScheduledTask -TaskPath ([string]$A.folder) -ErrorAction SilentlyContinue)) {
  if (-not $t.Settings.WakeToRun) { continue }
  $o.tasks += @{name=[string]$t.TaskName; start=[string]$t.Triggers[0].StartBoundary; state=[string]$t.State}
}
$o | ConvertTo-Json -Compress -Depth 5
"""

PS_CANCEL = r"""
$o = @{ok=$false}
try {
  $t = Get-ScheduledTask -TaskPath ([string]$A.folder) -TaskName ([string]$A.name) -ErrorAction Stop
  Unregister-ScheduledTask -TaskPath ([string]$A.folder) -TaskName ([string]$A.name) -Confirm:$false -ErrorAction Stop
  $o.ok = -not (Get-ScheduledTask -TaskPath ([string]$A.folder) -TaskName ([string]$A.name) -ErrorAction SilentlyContinue)
} catch { $o.error = $_.Exception.Message }
$o | ConvertTo-Json -Compress -Depth 5
"""

PS_TIMERS_ALLOWED = r"""
$o = @{}
$q = (powercfg /query SCHEME_CURRENT SUB_SLEEP RTCWAKE) 2>$null | Out-String
$ac = [regex]::Match($q, 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)')
$dc = [regex]::Match($q, 'Current DC Power Setting Index:\s*0x([0-9a-fA-F]+)')
if ($ac.Success) { $o.ac = [Convert]::ToInt32($ac.Groups[1].Value, 16) }
if ($dc.Success) { $o.dc = [Convert]::ToInt32($dc.Groups[1].Value, 16) }
$o | ConvertTo-Json -Compress -Depth 5
"""


def parse_when(text: str, now: dt.datetime | None = None) -> dt.datetime:
    """'7am', '07:30', '6:15 pm', 'tomorrow 8am', '2026-12-28 07:00' -> the next such time (never in the past)."""
    now = now or dt.datetime.now()
    t = str(text or "").strip().lower()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[ t](\d{1,2}):(\d{2})", t)
    if m:
        when = dt.datetime.strptime(f"{m.group(1)} {int(m.group(2)):02d}:{m.group(3)}", "%Y-%m-%d %H:%M")
    else:
        tomorrow = t.startswith("tomorrow")
        t = re.sub(r"^(?:tomorrow|today)\s*(?:at\s*)?", "", t).replace("at ", "").strip()
        m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
        if not m:
            raise ValueError(f"I couldn't read '{text}' as a time (try 7am, 06:30 or 2026-12-28 07:00)")
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if h > 23 or mi > 59:
            raise ValueError(f"'{text}' isn't a time of day")
        when = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        if tomorrow:
            when += dt.timedelta(days=1)
        elif when <= now:
            when += dt.timedelta(days=1)
    if when <= now:
        raise ValueError("that time has already passed")
    if when - now > dt.timedelta(days=31):
        raise ValueError("I only set wake times up to a month ahead")
    return when


def timers_allowed(runner=None) -> str:
    r = winps.run_json(PS_TIMERS_ALLOWED, {}, timeout=20, runner=runner) or {}
    ac, dc = r.get("ac"), r.get("dc")
    if ac is None and dc is None:
        return "I couldn't read the 'Allow wake timers' power setting."
    if ac == 0:
        return ("Note: 'Allow wake timers' is OFF on mains power in your power plan, so Windows may ignore this. Turn it on in "
                "Control Panel > Power Options > Change plan settings > Advanced > Sleep > Allow wake timers.")
    return "'Allow wake timers' is on" + (" (on battery it's off)" if dc == 0 else "") + "."


def wake_at(when_text: str, runner=None, now: dt.datetime | None = None) -> str:
    when = parse_when(when_text, now)
    name = "Pakman Wake " + when.strftime("%Y-%m-%d %H%M")
    r = winps.run_json(PS_CREATE, {"at": when.strftime("%Y-%m-%dT%H:%M"), "name": name, "folder": FOLDER}, timeout=40, runner=runner) or {}
    if not r.get("ok"):
        return f"I couldn't set the wake time: {r.get('error') or 'Task Scheduler gave no answer'}."
    if not r.get("wake"):
        return f"The task '{name}' was created, but Windows doesn't show 'wake the computer' on for it, so it won't wake the PC."
    return (f"Set: this PC will wake from sleep at {when.strftime('%A %d %b, %H:%M')} (task '{FOLDER}{name}', read back with "
            f"'wake the computer' on). {timers_allowed(runner)} It can't wake a PC that is shut down. "
            "Say 'cancel the wake timer' to remove it.")


def listing(runner=None) -> list[dict]:
    r = winps.run_json(PS_LIST, {"folder": FOLDER}, timeout=30, runner=runner) or {}
    t = r.get("tasks") or []
    return [x for x in (t if isinstance(t, list) else [t]) if isinstance(x, dict)]


def describe(runner=None) -> str:
    tasks = listing(runner)
    if not tasks:
        return "No Pakman wake times are set."
    return "Pakman wake times:\n" + "\n".join(f"  {x['name']} - {x['start']} ({x['state']})" for x in tasks)


def cancel(which: str = "", runner=None) -> str:
    tasks = listing(runner)
    if not tasks:
        return "No Pakman wake times are set."
    want = str(which or "").strip().lower()
    hits = [x for x in tasks if want and want in x["name"].lower()] if want else tasks
    if len(hits) != 1:
        return ("Which one? " if hits else f"No wake time matches '{which}'. ") + describe(runner)
    r = winps.run_json(PS_CANCEL, {"folder": FOLDER, "name": hits[0]["name"]}, timeout=30, runner=runner) or {}
    if r.get("ok"):
        return f"Removed the wake time '{hits[0]['name']}' (checked: it's gone from Task Scheduler)."
    return f"I couldn't remove '{hits[0]['name']}': {r.get('error') or 'it is still there'}."

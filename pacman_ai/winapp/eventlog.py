"""'Why did my PC crash / restart?' and 'what keeps crashing?' (blueprint 427): read-only review of the Windows event log.

Reads the System and Application logs (no administrator rights needed; the Security log is not read) for the events that
explain trouble: unexpected shutdowns and power loss, blue screens, app crashes and hangs, disk and file-system errors,
failed updates and driver problems. explain() groups them into plain sentences - pure, so it's tested everywhere.
Event text from other programs is treated as data, never as instructions."""
from __future__ import annotations

from collections import Counter

PS = r"""
$since = (Get-Date).AddDays(-[int]$A.days)
$want = @(
  @{ LogName='System'; Id=@(41,6008,1074,6005,6006); StartTime=$since },
  @{ LogName='System'; ProviderName='Microsoft-Windows-WER-SystemErrorReporting'; StartTime=$since },
  @{ LogName='System'; Id=@(7,11,51,55,98,129,153); StartTime=$since },
  @{ LogName='System'; ProviderName='Microsoft-Windows-WindowsUpdateClient'; Id=@(20,25,31); StartTime=$since },
  @{ LogName='Application'; Id=@(1000,1002); StartTime=$since }
)
$out = foreach ($f in $want) {
  try { Get-WinEvent -FilterHashtable $f -MaxEvents 200 -ErrorAction Stop | ForEach-Object {
      $props = @($_.Properties | Select-Object -First 3 | ForEach-Object { [string]$_.Value })
      @{ id = [int]$_.Id; provider = [string]$_.ProviderName; time = $_.TimeCreated.ToString('s'); log = [string]$_.LogName;
         level = [int]$_.Level; p = $props } } } catch { }
}
@{ events = @($out) } | ConvertTo-Json -Compress -Depth 4
"""


def classify(ev: dict) -> str | None:
    i, prov = int(ev.get("id") or 0), str(ev.get("provider") or "")
    if prov == "Microsoft-Windows-WER-SystemErrorReporting" or (i == 1001 and "SystemErrorReporting" in prov):
        return "bluescreen"
    if i == 41 and "Kernel-Power" in prov:
        return "power_loss"
    if i == 6008:
        return "unexpected_shutdown"
    if i == 1074:
        return "planned_restart"
    if i in (1000, 1002) and ev.get("log") == "Application":
        return "app_crash" if i == 1000 else "app_hang"
    if i in (7, 11, 51, 55, 98, 129, 153):
        return "disk"
    if "WindowsUpdateClient" in prov:
        return "update_failed" if i in (20, 31) else "update_ok"
    return None


def explain(events: list[dict], days: int = 7) -> str:
    kinds = Counter()
    crashes, hangs, restarts = Counter(), Counter(), []
    last: dict = {}
    for ev in events:
        k = classify(ev)
        if not k:
            continue
        kinds[k] += 1
        last[k] = max(last.get(k, ""), str(ev.get("time") or ""))
        p = ev.get("p") or []
        if k == "app_crash" and p:
            crashes[str(p[0])] += 1
        elif k == "app_hang" and p:
            hangs[str(p[0])] += 1
        elif k == "planned_restart" and p:
            restarts.append(str(p[0]))
    if not kinds:
        return f"Nothing worrying in Windows' logs for the last {days} days: no crashes, blue screens, unexpected shutdowns or disk errors."
    out = [f"From Windows' event logs (last {days} days):"]
    if kinds["bluescreen"]:
        out.append(f"- {kinds['bluescreen']} blue screen(s) (Windows crashed), last on {last['bluescreen'][:16].replace('T', ' ')}. Usually a driver "
                   "or hardware problem: update graphics/chipset drivers and Windows; if it keeps happening, test the memory (Windows Memory Diagnostic).")
    if kinds["power_loss"] or kinds["unexpected_shutdown"]:
        n = max(kinds["power_loss"], kinds["unexpected_shutdown"])
        out.append(f"- {n} time(s) the PC turned off without shutting down properly (power loss, a freeze, or holding the power button), "
                   f"last on {max(last.get('power_loss', ''), last.get('unexpected_shutdown', ''))[:16].replace('T', ' ')}."
                   + ("" if kinds["bluescreen"] else " With no blue screen logged, check power (cable, battery, overheating)."))
    if crashes:
        top = ", ".join(f"{a} ({n}x)" for a, n in crashes.most_common(4))
        out.append(f"- Apps that crashed: {top}. Updating or reinstalling the one that crashes most usually fixes it.")
    if hangs:
        out.append("- Apps that stopped responding: " + ", ".join(f"{a} ({n}x)" for a, n in hangs.most_common(4)) + ".")
    if kinds["disk"]:
        out.append(f"- {kinds['disk']} disk/storage error(s), last on {last['disk'][:16].replace('T', ' ')}. Back up your files, then check the "
                   "drive's health (it may be failing or a cable may be loose).")
    if kinds["update_failed"]:
        out.append(f"- {kinds['update_failed']} Windows Update install(s) failed. Settings > Windows Update > Retry usually fixes it.")
    if restarts and not (kinds["bluescreen"] or kinds["power_loss"] or kinds["unexpected_shutdown"]):
        out.append(f"- Restarts were planned (by {', '.join(sorted(set(restarts))[:3])}), not crashes.")
    return "\n".join(out)


def review(days: int = 7, runner=None) -> str:
    from . import winps
    days = max(1, min(int(days), 60))
    data = winps.run_json(PS, {"days": days}, timeout=60, runner=runner) or {}
    return explain(winps.as_list(data.get("events")), days)

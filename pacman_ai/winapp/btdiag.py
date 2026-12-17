"""'Why isn't my Bluetooth working?' (blueprint 397): read-only troubleshooting with one plain answer.

Reads: whether a Bluetooth radio exists and is On/Off/Disabled (WinRT Windows.Devices.Radios, the API Settings uses), the
Bluetooth Support Service (bthserv), and Bluetooth devices Windows reports a problem for (Win32_PnPEntity error code).
diagnose() is pure so each case is tested. Nothing is changed; turning the radio on is the existing system.bluetooth tool
and restarting the service goes through the elevation broker with approval."""
from __future__ import annotations

PS = r"""
$o = @{ radio = ''; service = ''; service_mode = ''; problems = @() }
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); if (-not $t.Wait(8000)) { throw 'timed out' }; $t.Result }
  [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
  $radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
  $bt = @($radios | Where-Object { [string]$_.Kind -eq 'Bluetooth' })
  $o.radio = if ($bt.Count) { [string]$bt[0].State } else { 'none' }
} catch { $o.radio = 'unknown' }
try { $s = Get-Service bthserv -ErrorAction Stop; $o.service = [string]$s.Status; $o.service_mode = [string]$s.StartType } catch { $o.service = 'missing' }
$o.problems = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Bluetooth' AND ConfigManagerErrorCode<>0" -ErrorAction SilentlyContinue |
  Select-Object -First 12 | ForEach-Object { @{ name = [string]$_.Name; code = [int]$_.ConfigManagerErrorCode } })
$o | ConvertTo-Json -Compress -Depth 3
"""

CODES = {   # Device Manager problem codes -> plain words
    1: "isn't set up correctly (driver problem)", 10: "can't start (driver problem)", 18: "needs its driver reinstalled",
    22: "is DISABLED in Device Manager", 24: "isn't present or isn't working", 28: "has no driver installed",
    31: "isn't working properly (driver)", 39: "has a corrupted or missing driver", 43: "was stopped by Windows because it reported problems",
    45: "isn't connected right now",
}


def diagnose(d: dict) -> str:
    radio = str(d.get("radio") or "unknown")
    problems = [p for p in (d.get("problems") or []) if isinstance(p, dict) and int(p.get("code") or 0) != 45]
    out = []
    if radio == "none" and not problems:
        return ("This PC has no Bluetooth adapter that Windows can see. If it should have one, it may be switched off in the BIOS, "
                "or it needs its driver from the PC maker's website. A USB Bluetooth dongle also works.")
    if d.get("service") in ("Stopped", "missing") or d.get("service_mode") == "Disabled":
        mode = " and is set to Disabled" if d.get("service_mode") == "Disabled" else ""
        out.append(f"The Bluetooth Support Service isn't running{mode}, so devices can't connect. I can restart it with your "
                   "approval (needs administrator)." if d.get("service") != "missing" else "The Bluetooth Support Service is missing.")
    if radio == "Off":
        out.append("Bluetooth is switched OFF. Say 'turn on bluetooth' (or check Airplane mode).")
    elif radio == "Disabled":
        out.append("The Bluetooth adapter is DISABLED (in Device Manager, or by Airplane mode / a hardware switch).")
    for p in problems[:6]:
        out.append(f"'{str(p.get('name') or 'A Bluetooth device')[:60]}' {CODES.get(int(p.get('code') or 0), 'has problem code ' + str(p.get('code')))}.")
    if any(int(p.get("code") or 0) in (1, 10, 18, 28, 31, 39, 43) for p in problems):
        out.append("For driver problems: Windows Update > Advanced options > Optional updates, or the PC maker's driver page; "
                   "removing the device in Device Manager and restarting also often fixes it.")
    if not out:
        state = "on" if radio == "On" else "in an unknown state"
        return (f"Bluetooth looks fine: the adapter is {state}, its service is running and Windows reports no device problems. "
                "If one device won't connect: turn it off and on, remove it in Settings > Bluetooth & devices and pair it again, "
                "and keep it close to the PC. Say 'list my bluetooth devices' to see what's paired and connected.")
    return "Bluetooth:\n- " + "\n- ".join(out)


def report(runner=None) -> str:
    from . import winps
    d = winps.run_json(PS, {}, timeout=45, runner=runner) or {}
    d["problems"] = winps.as_list(d.get("problems"))
    return diagnose(d)

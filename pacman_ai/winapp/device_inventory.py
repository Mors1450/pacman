"""Read-only Windows hardware inventory for the desktop Capability Center.

This module never changes device state. It uses built-in Windows CIM/PrintManagement
cmdlets and returns partial results when an optional subsystem is unavailable.
"""
from __future__ import annotations

import json
import os
import subprocess

from ..compat import CREATE_NO_WINDOW


_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$out = [ordered]@{ displays=@(); printers=@(); cameras=@(); bluetooth=@(); storage=@(); errors=@{} }
function Read-Section($name, $body) {
  try { $out[$name] = @(& $body) }
  catch { $out.errors[$name] = $_.Exception.Message }
}
Read-Section 'displays' {
  Get-CimInstance Win32_VideoController | ForEach-Object {
    [pscustomobject]@{ name=$_.Name; status=$_.Status; width=$_.CurrentHorizontalResolution; height=$_.CurrentVerticalResolution; refresh_hz=$_.CurrentRefreshRate }
  }
}
Read-Section 'printers' {
  Get-Printer | ForEach-Object { [pscustomobject]@{ name=$_.Name; status=[string]$_.PrinterStatus; type=$_.Type; shared=$_.Shared; default=$_.Default } }
}
Read-Section 'cameras' {
  Get-PnpDevice -PresentOnly -Class Camera,Image -ErrorAction Stop | ForEach-Object {
    [pscustomobject]@{ name=$_.FriendlyName; status=$_.Status; class=$_.Class }
  }
}
Read-Section 'bluetooth' {
  Get-PnpDevice -PresentOnly -Class Bluetooth -ErrorAction Stop | ForEach-Object {
    [pscustomobject]@{ name=$_.FriendlyName; status=$_.Status; class=$_.Class }
  }
}
Read-Section 'storage' {
  Get-Volume | Where-Object { $_.DriveLetter -or $_.DriveType -eq 'Fixed' } | ForEach-Object {
    [pscustomobject]@{ drive=$_.DriveLetter; label=$_.FileSystemLabel; filesystem=$_.FileSystem; type=[string]$_.DriveType; size_bytes=[int64]$_.Size; free_bytes=[int64]$_.SizeRemaining; health=[string]$_.HealthStatus }
  }
}
$out | ConvertTo-Json -Depth 5 -Compress
"""


def inventory(*, runner=None) -> dict:
    """Return installed/present device summaries. No serial numbers or user files are read."""
    if os.name != "nt":
        return {"supported": False, "platform": "non-windows", "displays": [], "printers": [],
                "cameras": [], "bluetooth": [], "storage": [], "errors": {}}
    run = runner or subprocess.run
    try:
        result = run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "RemoteSigned", "-Command", _SCRIPT],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode:
            raise RuntimeError((result.stderr or "PowerShell device query failed").strip()[:300])
        payload = json.loads(result.stdout or "{}")
        if not isinstance(payload, dict):
            raise RuntimeError("Windows returned an invalid device inventory")
        for key in ("displays", "printers", "cameras", "bluetooth", "storage"):
            if not isinstance(payload.get(key), list):
                payload[key] = [payload[key]] if payload.get(key) else []
        payload["supported"] = True
        payload["platform"] = "windows"
        return payload
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        return {"supported": True, "platform": "windows", "displays": [], "printers": [],
                "cameras": [], "bluetooth": [], "storage": [],
                "errors": {"inventory": f"{type(exc).__name__}: {exc}"[:300]}}

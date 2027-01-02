"""Put a picture on the Windows clipboard ("take a screenshot and copy it"), then CHECK the clipboard holds an image of that
size. One PowerShell call in STA mode (the clipboard needs it); the path goes in as an encoded parameter, never pasted into
the script text."""
from __future__ import annotations

import base64
import json
import subprocess

from ..compat import CREATE_NO_WINDOW

SCRIPT = r"""
param([string]$PathB64)
$path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($PathB64))
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$img = [System.Drawing.Image]::FromFile($path)
try {
  [System.Windows.Forms.Clipboard]::SetImage($img)
  Start-Sleep -Milliseconds 150
  $back = [System.Windows.Forms.Clipboard]::GetImage()
  if ($back) { @{ ok = $true; w = $back.Width; h = $back.Height; want_w = $img.Width; want_h = $img.Height } | ConvertTo-Json -Compress }
  else { @{ ok = $false } | ConvertTo-Json -Compress }
} finally { $img.Dispose() }
"""


def parse(out: str) -> dict:
    try:
        return json.loads((out or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False}


def copy_image(path: str, run=None) -> str:
    encoded_script = base64.b64encode(("& {" + SCRIPT + "} -PathB64 '" + base64.b64encode(str(path).encode("utf-8")).decode("ascii") + "'")
                                      .encode("utf-16-le")).decode("ascii")
    r = (run or subprocess.run)(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", encoded_script],
                                capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
    d = parse(getattr(r, "stdout", ""))
    if not d.get("ok") or (d.get("w"), d.get("h")) != (d.get("want_w"), d.get("want_h")):
        raise RuntimeError("the picture didn't land on the clipboard" + (f" ({str(getattr(r, 'stderr', ''))[:160]})" if getattr(r, "stderr", "") else ""))
    return f"copied to the clipboard (checked: a {d['w']}x{d['h']} picture is on it)"

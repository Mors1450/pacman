"""Webcam snapshots: ONE picture, only when you approve it (camera tools are HIGH risk, so they ALWAYS ask). Never records in the
background, never keeps the camera open.

Uses Windows' own camera API (Windows.Media.Capture.MediaCapture) through PowerShell, so no extra program is needed. Windows'
privacy switch (Settings > Privacy & security > Camera > "Let desktop apps access your camera") is respected: if it blocks the
camera, Pakman says exactly that instead of pretending."""
from __future__ import annotations

import base64
import subprocess
import time

from .. import paths

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$m = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$op = ($m | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$act = ($m | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function Await($o, $t) { $x = $op.MakeGenericMethod($t).Invoke($null, @($o)); $x.Wait(-1) | Out-Null; $x.Result }
function AwaitA($o) { $x = $act.Invoke($null, @($o)); $x.Wait(-1) | Out-Null }
[Windows.Media.Capture.MediaCapture, Windows.Media.Capture, ContentType = WindowsRuntime] | Out-Null
[Windows.Storage.StorageFolder, Windows.Storage, ContentType = WindowsRuntime] | Out-Null
[Windows.Media.MediaProperties.ImageEncodingProperties, Windows.Media.MediaProperties, ContentType = WindowsRuntime] | Out-Null
try {
  $mc = New-Object Windows.Media.Capture.MediaCapture
  $s = New-Object Windows.Media.Capture.MediaCaptureInitializationSettings
  $s.StreamingCaptureMode = [Windows.Media.Capture.StreamingCaptureMode]::Video
  AwaitA ($mc.InitializeAsync($s))
  $folder = Await ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync('%DIR%')) ([Windows.Storage.StorageFolder])
  $file = Await ($folder.CreateFileAsync('%NAME%', [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
  AwaitA ($mc.CapturePhotoToStorageFileAsync([Windows.Media.MediaProperties.ImageEncodingProperties]::CreateJpeg(), $file))
  $mc.Dispose()
  'OK'
} catch {
  $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }
  'ERR ' + $e.GetType().Name + ' ' + ('{0:X8}' -f $e.HResult) + ' ' + $e.Message
}
"""


def _q(s: str) -> str:
    return str(s).replace("'", "''")                    # PowerShell single-quoted string


def script(folder: str, name: str) -> str:
    return _SCRIPT.replace("%DIR%", _q(folder)).replace("%NAME%", _q(name))


def explain(line: str) -> str:
    """'ERR <type> <hresult> <message>' from the script -> a plain sentence with the exact fix."""
    low = line.lower()
    if "unauthorizedaccess" in low or "80070005" in low or "access is denied" in low:
        return ("Windows is blocking camera access. Turn on Settings > Privacy & security > Camera > 'Camera access' and "
                "'Let desktop apps access your camera', then ask again.")
    if "c00dabe0" in low or "no capture devices" in low or "not found" in low and "device" in low:
        return "No webcam found (none plugged in, or it's disabled in Device Manager)."
    if "in use" in low or "c00d3704" in low or "8007001f" in low:
        return "The webcam is busy in another app (Teams, Zoom, Camera...). Close it and ask again."
    return "camera capture failed: " + line.removeprefix("ERR ").strip()[:200]


def snap(run=subprocess.run) -> str:
    folder = paths.sub("screens")
    name = f"camera_{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    enc = base64.b64encode(script(str(folder), name).encode("utf-16-le")).decode()
    from ..compat import CREATE_NO_WINDOW
    try:
        r = run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], capture_output=True, text=True,
                timeout=45, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"camera capture failed: {e}") from e
    last = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
    status = last[-1].strip() if last else (r.stderr or "").strip()[:200]
    out = folder / name
    if status != "OK" or not out.exists() or out.stat().st_size == 0:
        raise RuntimeError(explain(status or "no answer from Windows"))
    return str(out)

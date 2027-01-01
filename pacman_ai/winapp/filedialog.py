"""Save As / Open dialogs (blueprint 108): put a file path into the standard Windows file dialog that's in front and press
Save/Open - through UI Automation (the dialog's own 'File name' box - AutomationId 1148 in Open, 1001 in Save As - and its
default button, id 1), not by
guessing pixels. Then check what really happened: the dialog closed, and for Save the file now exists on disk.

If Windows asks a follow-up question ('... already exists. Do you want to replace it?'), Pakman does NOT answer it for you:
it stops and says so, because replacing a file is your decision. The path comes from you; dialog text is data."""
from __future__ import annotations

import os
import time
from ..paths import expand as _expand

PS = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);' -Name W -Namespace PFD
$AE = [System.Windows.Automation.AutomationElement]
$h = [PFD.W]::GetForegroundWindow()
$dlg = $AE::FromHandle($h)
$o = @{ found = $false; title = [string]$dlg.Current.Name; cls = [string]$dlg.Current.ClassName; closed = $false; followup = '' }
if ($o.cls -ne '#32770') { $o | ConvertTo-Json -Compress; return }
$id = { param($v) New-Object System.Windows.Automation.PropertyCondition($AE::AutomationIdProperty, $v) }
# The File name box is AutomationId 1148 in the Open dialog and 1001 in Save As. In the Open dialog 1001 is a DIFFERENT box,
# so filling it and pressing Open did nothing (found by the real Open-dialog test on CI-Windows run 51925537858).
$ids = if ([string]$A.mode -eq 'open') { @('1148', '1001') } else { @('1001', '1148') }
$box = $null
foreach ($i in $ids) { if (-not $box) { $box = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (& $id $i)) } }
$o.box_id = if ($box) { [string]$box.Current.AutomationId } else { '' }
$editCond = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)
$edit = $null
if ($box) { if ($box.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit') { $edit = $box } else { $edit = $box.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $editCond) } }
$btn = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Children, (& $id '1'))
if (-not $btn) { $btn = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (& $id '1')) }
if (-not $box -or -not $btn) { $o | ConvertTo-Json -Compress; return }
$o.found = $true
$o.button = [string]$btn.Current.Name
Add-Type -TypeDefinition @'
using System; using System.Text; using System.Runtime.InteropServices;
public static class PakmanDlgEdit {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, string l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, StringBuilder l);
  public static void Set(IntPtr h, string s) { SendMessage(h, 0x000C, IntPtr.Zero, s); }
  public static string Get(IntPtr h) { var b = new StringBuilder(1024); SendMessage(h, 0x000D, (IntPtr)1024, b); return b.ToString(); }
}
'@
$vp = $null
foreach ($c in @($edit, $box)) { if ($c -and -not $vp) { try { $vp = $c.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern) } catch { $vp = $null } } }
$hwndEdit = if ($edit) { [IntPtr]$edit.Current.NativeWindowHandle } else { [IntPtr]$box.Current.NativeWindowHandle }
if ($vp) { $vp.SetValue([string]$A.path); $o.how = 'uia' }
elseif ($hwndEdit -ne [IntPtr]::Zero) { [PakmanDlgEdit]::Set($hwndEdit, [string]$A.path); $o.how = 'win32' }
else { $o | ConvertTo-Json -Compress; return }
Start-Sleep -Milliseconds 150
$o.typed = if ($vp) { [string]$vp.Current.Value } else { [PakmanDlgEdit]::Get($hwndEdit) }
if ($o.typed -ne [string]$A.path) { $o | ConvertTo-Json -Compress; return }
try { $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke() }
catch { [void][PakmanDlgEdit]::SendMessage([IntPtr]$btn.Current.NativeWindowHandle, 0x00F5, [IntPtr]::Zero, [string]$null) }   # BM_CLICK
$end = (Get-Date).AddSeconds(6)
while ((Get-Date) -lt $end) {
  Start-Sleep -Milliseconds 200
  if (-not [PFD.W]::IsWindow($h)) { $o.closed = $true; break }
  $f = [PFD.W]::GetForegroundWindow()
  if ($f -ne $h) { $fe = $AE::FromHandle($f); if ([string]$fe.Current.ClassName -eq '#32770') {
      $o.followup = [string]$fe.Current.Name
      $t = $fe.FindAll([System.Windows.Automation.TreeScope]::Descendants,
           (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text)))
      $txt = @($t | ForEach-Object { [string]$_.Current.Name }) -join ' '
      $o.followup_text = $txt.Substring(0, [Math]::Min(300, $txt.Length))
      break } }
}
$o | ConvertTo-Json -Compress
"""


def check_path(path: str, mode: str) -> str:
    p = os.path.abspath(os.path.expandvars(_expand(str(path or "").strip().strip('"'))))
    if not os.path.basename(p):
        raise ValueError("give a full file path, e.g. C:\\Users\\me\\Documents\\notes.txt")
    if mode == "open" and not os.path.isfile(p):
        raise ValueError(f"there's no file at {p}")
    if mode == "save" and not os.path.isdir(os.path.dirname(p)):
        raise ValueError(f"the folder {os.path.dirname(p)} doesn't exist")
    return p


def explain(r: dict, path: str, mode: str, existed_before: tuple | None, after) -> str:
    """after() -> (exists, mtime, size) read from disk once the dialog has closed."""
    if r.get("cls") != "#32770":
        return f"The window in front ('{str(r.get('title') or '')[:60]}') isn't a Save/Open dialog. Open the dialog first (e.g. Ctrl+Shift+S)."
    if not r.get("found"):
        return "That dialog doesn't have the standard File name box and button, so I didn't touch it."
    if r.get("typed") not in (None, path):
        return "The File name box didn't take the path, so I didn't press anything."
    if r.get("followup"):
        return (f"Windows is asking: '{str(r.get('followup_text') or r['followup'])[:200]}'. I stopped there - answer it yourself "
                "(replacing a file is your call).")
    if not r.get("closed"):
        return f"I entered the path and pressed {r.get('button') or 'the button'}, but the dialog is still open - check it for a message."
    if mode == "open":
        return f"Opened {path} through the dialog (checked: the dialog closed)."
    deadline = time.time() + 5
    exists, mtime, size = after()
    while time.time() < deadline and not (exists and (existed_before is None or (mtime, size) != existed_before[1:])):
        time.sleep(0.2)
        exists, mtime, size = after()
    if exists and (existed_before is None or (mtime, size) != existed_before[1:]):
        return f"Saved {path} ({size:,} bytes, checked on disk)."
    return f"The dialog closed but {path} {'did not change' if exists else 'was not created'} - the app may have shown an error."


def _stat(path: str):
    try:
        st = os.stat(path)
        return True, st.st_mtime, st.st_size
    except OSError:
        return False, 0.0, 0


def _wait_for_dialog(seconds: float = 6.0) -> None:
    """A Save/Open dialog opens a moment after Ctrl+S: wait (bounded) until a standard dialog window (#32770) is in front."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    end = time.time() + seconds
    while time.time() < end:
        h = u.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(64)
        if h and u.GetClassNameW(h, buf, 64) and buf.value == "#32770":
            return
        time.sleep(0.1)


def fill(path: str, mode: str = "save", runner=None) -> str:
    """Fill the dialog in front and press Save/Open. Raises (never 'succeeds') when there was no dialog, it wasn't filled,
    Windows asked a follow-up question, or the file wasn't saved - the message says which."""
    from . import winps
    mode = "open" if str(mode).lower().startswith("o") else "save"
    p = check_path(path, mode)
    before = _stat(p)
    if runner is None and os.name == "nt":
        _wait_for_dialog()
        from . import desktop_win as _dw
        _dw.guard_input(_dw.foreground(), "fill the file dialog of")    # per-app permissions: the dialog's owner app
    r = winps.run_json(PS, {"path": p, "mode": mode}, timeout=30, runner=runner) or {}
    msg = explain(r, p, mode, before if before[0] else None, lambda: _stat(p))
    if not msg.startswith(("Saved ", "Opened ")):
        raise RuntimeError(msg)
    return msg

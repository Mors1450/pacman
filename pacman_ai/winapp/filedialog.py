"""Save As / Open dialogs (blueprint 108): put a file path into the standard Windows file dialog that's in front and press
Save/Open - through UI Automation (the dialog's own 'File name' box, AutomationId 1001, and its default button, id 1), not by
guessing pixels. Then check what really happened: the dialog closed, and for Save the file now exists on disk.

If Windows asks a follow-up question ('... already exists. Do you want to replace it?'), Pakman does NOT answer it for you:
it stops and says so, because replacing a file is your decision. The path comes from you; dialog text is data."""
from __future__ import annotations

import os
import time

PS = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);' -Name W -Namespace PFD
$AE = [System.Windows.Automation.AutomationElement]
$h = [PFD.W]::GetForegroundWindow()
$dlg = $AE::FromHandle($h)
$o = @{ found = $false; title = [string]$dlg.Current.Name; cls = [string]$dlg.Current.ClassName; closed = $false; followup = '' }
if ($o.cls -ne '#32770') { $o | ConvertTo-Json -Compress; return }
$id = { param($v) New-Object System.Windows.Automation.PropertyCondition($AE::AutomationIdProperty, $v) }
$box = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (& $id '1001'))
if ($box -and $box.Current.ControlType.ProgrammaticName -eq 'ControlType.ComboBox') {
  $edit = $box.FindFirst([System.Windows.Automation.TreeScope]::Children,
          (New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)))
  if ($edit) { $box = $edit } }
$btn = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Children, (& $id '1'))
if (-not $btn) { $btn = $dlg.FindFirst([System.Windows.Automation.TreeScope]::Descendants, (& $id '1')) }
if (-not $box -or -not $btn) { $o | ConvertTo-Json -Compress; return }
$o.found = $true
$o.button = [string]$btn.Current.Name
# UIA providers differ: some common-dialog edit controls expose ValuePattern, others only accept keyboard input.
$vp = [System.Windows.Automation.ValuePattern]::Pattern
$ip = [System.Windows.Automation.InvokePattern]::Pattern
if (@($box.GetSupportedPatterns()) -contains $vp) {
  try {
    $box.GetCurrentPattern($vp).SetValue([string]$A.path)
    Start-Sleep -Milliseconds 150
    $o.typed = [string]$box.GetCurrentPattern($vp).Current.Value
  } catch { $o.typed = '' }
}
if ($o.typed -ne [string]$A.path) {
  Add-Type -AssemblyName System.Windows.Forms
  [void]$box.SetFocus()
  [System.Windows.Forms.SendKeys]::SendWait('^a')
  $escaped = [string]::Concat((foreach ($ch in [string]$A.path) {
    if ('{}+^%~()[]'.Contains([string]$ch)) { '{' + $ch + '}' } else { [string]$ch }
  }))
  [System.Windows.Forms.SendKeys]::SendWait($escaped)
  Start-Sleep -Milliseconds 200
  $o.input_method = 'keyboard'
} else { $o.input_method = 'ValuePattern' }
# InvokePattern is not implemented by every dialog provider; Enter activates the focused default Save/Open button.
if (@($btn.GetSupportedPatterns()) -contains $ip) {
  try { $btn.GetCurrentPattern($ip).Invoke() }
  catch { [System.Windows.Forms.SendKeys]::SendWait('{ENTER}') }
} else {
  Add-Type -AssemblyName System.Windows.Forms
  [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
}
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
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"'))))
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


def fill(path: str, mode: str = "save", runner=None) -> str:
    from . import winps
    mode = "open" if str(mode).lower().startswith("o") else "save"
    p = check_path(path, mode)
    before = _stat(p)
    r = winps.run_json(PS, {"path": p}, timeout=30, runner=runner) or {}
    return explain(r, p, mode, before if before[0] else None, lambda: _stat(p))

"""Windows UI Automation: what buttons, links and fields are in the window in front, and exactly where. This is what lets Pakman click
"Save" by name instead of guessing pixels from a screenshot. Uses the .NET UIAutomation client through PowerShell (nothing to install).
`parse` is pure (JSON text -> node dicts) so it is tested without Windows."""
from __future__ import annotations

import base64
import json
import subprocess

from ..compat import CREATE_NO_WINDOW

# UI Automation control type -> the role names computer/uitree.py already understands
ROLES = {"button": "push button", "hyperlink": "link", "edit": "entry", "checkbox": "check box", "radiobutton": "radio button",
         "combobox": "combo box", "menuitem": "menu item", "tabitem": "page tab", "listitem": "list item", "splitbutton": "push button",
         "treeitem": "tree item", "slider": "slider", "spinner": "spin button", "dataitem": "list item", "window": "dialog",
         "document": "text", "text": "text", "toolbar": "tool bar button"}

SCRIPT = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();' -Name W -Namespace PM
$A = [System.Windows.Automation.AutomationElement]
$h = if (%HWND% -gt 0) { [IntPtr]%HWND% } else { [PM.W]::GetForegroundWindow() }
if ($h -eq [IntPtr]::Zero) { '[]'; exit }
$root = $A::FromHandle($h)
$types = 'Button','Hyperlink','Edit','CheckBox','RadioButton','ComboBox','MenuItem','TabItem','ListItem','SplitButton','TreeItem','Slider','Spinner'
$conds = @(); foreach ($t in $types) { $ct = [System.Windows.Automation.ControlType]::$t; $conds += New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $ct) }
$or = New-Object System.Windows.Automation.OrCondition([System.Windows.Automation.Condition[]]$conds)
$found = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $or)
$out = New-Object System.Collections.ArrayList
$app = $root.Current.Name
for ($i = 0; $i -lt [Math]::Min($found.Count, %MAX%); $i++) {
  $e = $found.Item($i); $c = $e.Current; $r = $c.BoundingRectangle
  if ($c.IsOffscreen -or $r.IsEmpty -or [double]::IsInfinity($r.X)) { continue }
  $st = @('showing'); if ($c.IsEnabled) { $st += 'enabled' }; if ($c.HasKeyboardFocus) { $st += 'focused' }
  $role = $c.ControlType.ProgrammaticName.Replace('ControlType.', '').ToLower()
  if ($c.IsPassword) { $role = 'password text' }
  [void]$out.Add(@{ role = $role; name = $c.Name; x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height; app = $app; states = $st })
}
# Classic Win32 menu bars are not consistently exposed in the UI Automation tree.
# Read their real labels and screen rectangles through user32 so the same semantic
# tree can represent both classic and modern Windows applications.
Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class PakmanNativeMenu {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr hMenu);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuString(IntPtr hMenu, uint item, StringBuilder text, int max, uint flags);
  [DllImport("user32.dll")] public static extern bool GetMenuItemRect(IntPtr hWnd, IntPtr hMenu, uint item, out RECT rect);
}
'@
$nativeMenu = [PakmanNativeMenu]::GetMenu($h)
if ($nativeMenu -ne [IntPtr]::Zero) {
  $count = [PakmanNativeMenu]::GetMenuItemCount($nativeMenu)
  for ($i = 0; $i -lt [Math]::Min($count, 40); $i++) {
    $label = New-Object System.Text.StringBuilder 256
    [void][PakmanNativeMenu]::GetMenuString($nativeMenu, [uint32]$i, $label, $label.Capacity, 0x400)
    $rect = New-Object PakmanNativeMenu+RECT
    if ($label.Length -gt 0 -and [PakmanNativeMenu]::GetMenuItemRect($h, $nativeMenu, [uint32]$i, [ref]$rect)) {
      [void]$out.Add(@{ role = 'menu item'; name = $label.ToString().Replace('&',''); x = $rect.Left; y = $rect.Top; w = $rect.Right-$rect.Left; h = $rect.Bottom-$rect.Top; app = $app; states = @('showing','enabled') })
    }
  }
}
$out | ConvertTo-Json -Compress -Depth 4
"""


def parse(text: str) -> list[dict]:
    """PowerShell JSON -> node dicts for uitree.build(). One node comes back as an object, none as nothing, many as a list."""
    text = (text or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for n in data if isinstance(data, list) else []:
        if not isinstance(n, dict):
            continue
        role = ROLES.get(str(n.get("role", "")).lower(), str(n.get("role", "")).lower())
        out.append({"role": role, "name": str(n.get("name") or ""), "x": n.get("x", 0), "y": n.get("y", 0), "w": n.get("w", 0), "h": n.get("h", 0),
                    "app": str(n.get("app") or ""), "states": set(n.get("states") or ["showing"])})
    return out


def nodes(max_nodes: int = 400, seconds: float = 8.0, hwnd: int | None = None) -> list[dict]:
    """Controls of the window in front. Output is forced to UTF-8 (the console code page mangled names like 'Größe' or 'café')."""
    global last_error
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + SCRIPT.replace("%MAX%", str(int(max_nodes))).replace("%HWND%", str(int(hwnd or 0)))
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        last_error = f"UI Automation didn't answer within {seconds:g} s"
        return []
    except (OSError, subprocess.SubprocessError) as e:
        last_error = f"couldn't start PowerShell: {e}"
        return []
    found = parse(r.stdout) if r.returncode == 0 else []
    last_error = "" if found or (r.returncode == 0 and r.stdout.strip() in ("", "[]")) else \
        f"exit {r.returncode}; out: {r.stdout.strip()[:160]!r}; err: {_clixml(r.stderr)[:300]!r}"
    return found


last_error = ""                     # why the last nodes() call returned nothing (empty when it simply found no controls)

DUMP = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();' -Name W -Namespace PMD
$A = [System.Windows.Automation.AutomationElement]
$h = if (%HWND% -gt 0) { [IntPtr]%HWND% } else { [PMD.W]::GetForegroundWindow() }
"foreground=" + $h
if ($h -eq [IntPtr]::Zero) { exit }
$root = $A::FromHandle($h)
"root=" + $root.Current.Name + " | " + $root.Current.ClassName + " | " + $root.Current.FrameworkId
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
"descendants=" + $all.Count
for ($i = 0; $i -lt [Math]::Min($all.Count, 40); $i++) { $c = $all.Item($i).Current
  $c.ControlType.ProgrammaticName + " '" + $c.Name + "' offscreen=" + $c.IsOffscreen + " rect=" + $c.BoundingRectangle }
"""


def debug_tree(seconds: float = 20.0, hwnd: int | None = None) -> str:
    """Raw UI Automation view of the window in front (for diagnostics: what Windows really exposes)."""
    script = DUMP.replace("%HWND%", str(int(hwnd or 0)))
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return f"couldn't run: {e}"
    return (r.stdout.strip() + ("\nERR: " + _clixml(r.stderr)[:300] if r.returncode else ""))[:4000]


def _clixml(err: str) -> str:
    """-EncodedCommand reports errors as CLIXML; keep just the message text."""
    import re
    msgs = re.findall(r'<S S="Error">(.*?)</S>', err or "")
    return " ".join(m.replace("_x000D__x000A_", " ") for m in msgs).strip() or (err or "").strip()


def invoke(name: str, role: str = "") -> str:
    """Invoke a visible Windows UI Automation control by exact name, without guessing its pixel position."""
    import os
    if os.name != "nt":
        raise RuntimeError("direct UI Automation patterns are only available on Windows")
    name = str(name or "").strip()[:200]
    role = str(role or "").strip().lower()[:60]
    if not name:
        raise ValueError("a control name is required")
    name64 = base64.b64encode(name.encode("utf-8")).decode("ascii")
    role64 = base64.b64encode(role.encode("utf-8")).decode("ascii")
    script = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%NAME%'))
$role = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%ROLE%'))
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();' -Name W -Namespace PM
$A = [System.Windows.Automation.AutomationElement]
$root = $A::FromHandle([PM.W]::GetForegroundWindow())
if (-not $root) { throw 'No active window.' }
$map = @{
  'push button'='Button'; 'button'='Button'; 'link'='Hyperlink'; 'menu item'='MenuItem';
  'tool bar button'='ToolBar'; 'check box'='CheckBox'; 'toggle button'='Button';
  'radio button'='RadioButton'; 'combo box'='ComboBox'; 'page tab'='TabItem'
}
$want = $map[$role]
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$hits = @()
for ($i=0; $i -lt $all.Count; $i++) {
  $e = $all.Item($i); $c = $e.Current
  if ($c.Name -ceq $name -and $c.IsEnabled -and (-not $want -or $c.ControlType.ProgrammaticName -match ('\.' + $want + '$'))) { $hits += $e }
}
if ($hits.Count -eq 0 -and ($role -eq 'menu item' -or -not $role)) {
  # Classic Win32 menu bars are not UIA elements. Resolve the exact native label,
  # then click its measured menu rectangle instead of guessing a screen coordinate.
  Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class PakmanInvokeMenu {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern IntPtr GetMenu(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern int GetMenuItemCount(IntPtr hMenu);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetMenuString(IntPtr hMenu, uint item, StringBuilder text, int max, uint flags);
  [DllImport("user32.dll")] public static extern bool GetMenuItemRect(IntPtr hWnd, IntPtr hMenu, uint item, out RECT rect);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
}
'@
  $h = [PM.W]::GetForegroundWindow(); $m = [PakmanInvokeMenu]::GetMenu($h)
  if ($m -ne [IntPtr]::Zero) {
    for ($i=0; $i -lt [PakmanInvokeMenu]::GetMenuItemCount($m); $i++) {
      $label = New-Object System.Text.StringBuilder 256
      [void][PakmanInvokeMenu]::GetMenuString($m, [uint32]$i, $label, $label.Capacity, 0x400)
      if ($label.ToString().Replace('&','') -ceq $name) {
        $r = New-Object PakmanInvokeMenu+RECT
        if ([PakmanInvokeMenu]::GetMenuItemRect($h, $m, [uint32]$i, [ref]$r)) {
          $x=[int](($r.Left+$r.Right)/2); $y=[int](($r.Top+$r.Bottom)/2)
          [void][PakmanInvokeMenu]::SetCursorPos($x,$y)
          [PakmanInvokeMenu]::mouse_event(2,0,0,0,[UIntPtr]::Zero)
          [PakmanInvokeMenu]::mouse_event(4,0,0,0,[UIntPtr]::Zero)
          'PAKMAN_OK: opened native menu'; exit 0
        }
      }
    }
  }
}
if ($hits.Count -eq 0) { throw "No enabled '$role' control named '$name' in the active window." }
if ($hits.Count -gt 1) { throw "More than one '$name' control is visible. Use the screen coordinates." }
$e = $hits[0]
try { $p = $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern); $p.Invoke(); 'PAKMAN_OK: invoked'; exit 0 } catch {}
try { $p = $e.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern); $p.Toggle(); 'PAKMAN_OK: toggled'; exit 0 } catch {}
try { $p = $e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern); $p.Select(); 'PAKMAN_OK: selected'; exit 0 } catch {}
try { $p = $e.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern); if ($p.Current.ExpandCollapseState -eq 'Collapsed') { $p.Expand() } else { $p.Collapse() }; 'PAKMAN_OK: expanded/collapsed'; exit 0 } catch {}
throw "The '$name' control doesn't expose an invokable UI Automation pattern."
"""
    script = script.replace("%NAME%", name64).replace("%ROLE%", role64)
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        r = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, text=True, encoding="utf-8", timeout=15, creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"Windows UI Automation failed: {e}") from None
    out = (r.stdout or "").strip()
    if r.returncode or "PAKMAN_OK:" not in out:
        why = (r.stderr or out or "UI Automation couldn't invoke that control.").strip()
        raise RuntimeError(why[-260:])
    return out.split("PAKMAN_OK:", 1)[1].strip()


# ------------------------------------------------------------------ grounded observation and verified actions (blueprint 71-77, 96, 112-114)
# Both scripts take their parameters as base64 JSON (never interpolated into code) and answer with one JSON object.
_PRELUDE = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h); [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);' -Name W -Namespace PMOBS
$P = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%PARAMS%')) | ConvertFrom-Json
$A = [System.Windows.Automation.AutomationElement]
function Out($o) { $o | ConvertTo-Json -Compress -Depth 6; exit 0 }
$h = if ([int64]$P.hwnd -gt 0) { [IntPtr][int64]$P.hwnd } else { [PMOBS.W]::GetForegroundWindow() }
if ($h -eq [IntPtr]::Zero -or -not [PMOBS.W]::IsWindow($h)) { Out @{ ok = $false; code = 'NO_WINDOW'; error = 'that window is gone (or there is no window in front)' } }
$root = $A::FromHandle($h)
$rootPid = $root.Current.ProcessId
function Info($e) {
  $c = $e.Current; $r = $c.BoundingRectangle
  $d = [ordered]@{ aid = [string]$c.AutomationId; rid = (($e.GetRuntimeId()) -join '.'); name = [string]$c.Name
                   type = $c.ControlType.ProgrammaticName.Replace('ControlType.', ''); enabled = [bool]$c.IsEnabled
                   offscreen = [bool]$c.IsOffscreen; focused = [bool]$c.HasKeyboardFocus; pid = [int]$c.ProcessId; password = [bool]$c.IsPassword }
  if ($r.IsEmpty -or [double]::IsInfinity($r.X)) { $d.rect = $null } else { $d.rect = @([int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height) }
  $o = $null
  if ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$o)) { $d.toggle = $o.Current.ToggleState.ToString() }
  $o = $null
  if (-not $c.IsPassword -and $e.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$o)) { $d.value = [string]$o.Current.Value }
  return $d
}
function Win() {
  $c = $root.Current; $r = $c.BoundingRectangle
  return [ordered]@{ hwnd = [int64]$h; title = [string]$c.Name; class = [string]$c.ClassName; pid = [int]$rootPid
                     rect = @([int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height); foreground = ([PMOBS.W]::GetForegroundWindow() -eq $h)
                     framework = [string]$c.FrameworkId }
}
function Find($sel) {
  if ($sel.aid) { $cond = New-Object System.Windows.Automation.PropertyCondition($A::AutomationIdProperty, [string]$sel.aid) }
  else { $cond = New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, [string]$sel.name) }
  $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
  $hits = @()
  foreach ($e in $all) {
    $c = $e.Current
    if ($c.ProcessId -ne $rootPid) { continue }                          # ownership: only controls of THIS window's process
    if ($sel.type -and $c.ControlType.ProgrammaticName -ne ('ControlType.' + [string]$sel.type)) { continue }
    if ($sel.aid -and $sel.name -and $c.Name -cne [string]$sel.name) { continue }
    $hits += ,$e
  }
  return ,$hits
}
"""

_ELEMENTS = _PRELUDE + r"""
$keep = 'Button','Hyperlink','Edit','CheckBox','RadioButton','ComboBox','MenuItem','TabItem','ListItem','SplitButton','TreeItem','Slider','Spinner','Text','Document','Hyperlink','MenuBar','Menu','Tab','List','Tree','ToolBar','StatusBar'
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Automation]::ControlViewCondition)
$els = New-Object System.Collections.ArrayList
foreach ($e in $all) {
  if ($els.Count -ge [int]$P.max) { break }
  $t = $e.Current.ControlType.ProgrammaticName.Replace('ControlType.', '')
  if ($keep -notcontains $t) { continue }
  [void]$els.Add((Info $e))
}
Out @{ ok = $true; window = (Win); elements = $els; total = $all.Count }
"""

_ACT = _PRELUDE + r"""
$hits = Find $P.sel
if ($hits.Count -eq 0) { Out @{ ok = $false; code = 'NOT_FOUND'; error = 'no matching control in that window'; window = (Win) } }
if ($hits.Count -gt 1) { $l = @(); foreach ($x in $hits) { $l += ,(Info $x) }; Out @{ ok = $false; code = 'AMBIGUOUS'; error = 'more than one control matches'; matches = $l } }
$e = $hits[0]; $before = Info $e
$stale = $false; $moved = $false
if ($P.observed) {
  if ($P.observed.rid -and $P.observed.rid -ne $before.rid) { $stale = $true }
  if ($P.observed.rect -and $before.rect) { for ($i = 0; $i -lt 4; $i++) { if ([Math]::Abs([int]$P.observed.rect[$i] - [int]$before.rect[$i]) -gt 2) { $moved = $true } } }
}
if ($before.offscreen -or -not $before.rect) { Out @{ ok = $false; code = 'NOT_VISIBLE'; error = 'the control is not visible'; before = $before; stale = $stale } }
if (-not $before.enabled) { Out @{ ok = $false; code = 'DISABLED'; error = 'the control is disabled'; before = $before; stale = $stale } }
$how = ''
$o = $null
switch ([string]$P.action) {
  'invoke' {
    if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$o)) { $o.Invoke(); $how = 'InvokePattern' }
    elseif ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$o)) { $o.Toggle(); $how = 'TogglePattern' }
    elseif ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$o)) { $o.Select(); $how = 'SelectionItemPattern' }
    elseif ($e.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$o)) {
      if ($o.Current.ExpandCollapseState -eq 'Collapsed') { $o.Expand() } else { $o.Collapse() }; $how = 'ExpandCollapsePattern' }
  }
  'toggle' { if ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$o)) { $o.Toggle(); $how = 'TogglePattern' } }
  'set_value' {
    if ($before.password) { Out @{ ok = $false; code = 'PASSWORD_FIELD'; error = 'Pakman never types into password fields'; before = $before } }
    if ($e.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$o)) {
      if ($o.Current.IsReadOnly) { Out @{ ok = $false; code = 'READ_ONLY'; error = 'the field is read-only'; before = $before } }
      $o.SetValue([string]$P.value); $how = 'ValuePattern' }
  }
  'focus' { $e.SetFocus(); $how = 'SetFocus' }
  'select' { if ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$o)) { $o.Select(); $how = 'SelectionItemPattern' } }
}
if (-not $how) { Out @{ ok = $false; code = 'NO_PATTERN'; error = ('the control has no UI Automation pattern for ' + [string]$P.action); before = $before } }
# re-observe: the acted-on control again (fresh lookup) and, if asked, an expected postcondition, waiting up to wait_ms
$deadline = (Get-Date).AddMilliseconds([int]$P.wait_ms)
$met = $null; $seen = $null
do {
  $alive = [PMOBS.W]::IsWindow($h)
  if (-not $alive) { break }
  if ($P.expect) {
    $x = Find $P.expect
    if ($x.Count -eq 1) { $seen = Info $x[0]; $v = $seen[[string]$P.expect.prop]; $met = ([string]$v -ceq [string]$P.expect.equals) } else { $met = $false; $seen = @{ matches = $x.Count } }
    if ($met) { break }
  } else { break }
  Start-Sleep -Milliseconds 50
} while ((Get-Date) -lt $deadline)
$after = $null
if ($alive) { $a = Find $P.sel; if ($a.Count -eq 1) { $after = Info $a[0] } }
Out @{ ok = $true; how = $how; stale = $stale; moved = $moved; before = $before; after = $after; window_alive = [bool]$alive
       expect = $(if ($P.expect) { @{ met = [bool]$met; seen = $seen } } else { $null }) }
"""

ACTIONS = ("invoke", "toggle", "set_value", "focus", "select")


class UiaError(RuntimeError):
    def __init__(self, code: str, message: str, data: dict | None = None):
        super().__init__(message)
        self.code, self.data = code, data or {}


def _params_b64(params: dict) -> str:
    return base64.b64encode(json.dumps(params, ensure_ascii=False).encode("utf-8")).decode("ascii")


def _run_json(script: str, params: dict, seconds: float) -> dict:
    import os
    if os.name != "nt":
        raise UiaError("UNSUPPORTED", "Windows UI Automation is only available on Windows")
    body = script.replace("%PARAMS%", _params_b64(params))
    encoded = base64.b64encode(body.encode("utf-16le")).decode("ascii")
    try:
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds, creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise UiaError("TIMEOUT", f"UI Automation didn't answer within {seconds:g} s") from None
    except (OSError, subprocess.SubprocessError) as e:
        raise UiaError("POWERSHELL", f"couldn't start PowerShell: {e}") from None
    return parse_result(r.stdout, r.returncode, _clixml(r.stderr))


def parse_result(stdout: str, code: int = 0, err: str = "") -> dict:
    """The last JSON object a script printed. Pure (tested everywhere)."""
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    raise UiaError("SCRIPT", f"UI Automation script failed (exit {code}): {(err or stdout or '').strip()[:300]}")


def selector(automation_id: str = "", name: str = "", type: str = "") -> dict:
    """A UIA selector: AutomationId first (stable), else the exact name; optionally the control type (Button, Edit, ...)."""
    aid, name, type = str(automation_id or "").strip()[:200], str(name or "").strip()[:200], str(type or "").strip()
    if not aid and not name:
        raise ValueError("give the control's automation id or its exact name")
    t = {"button": "Button", "link": "Hyperlink", "hyperlink": "Hyperlink", "edit": "Edit", "field": "Edit", "text box": "Edit",
         "checkbox": "CheckBox", "check box": "CheckBox", "radio button": "RadioButton", "radiobutton": "RadioButton",
         "combo box": "ComboBox", "combobox": "ComboBox", "menu item": "MenuItem", "menuitem": "MenuItem", "tab": "TabItem",
         "tabitem": "TabItem", "list item": "ListItem", "listitem": "ListItem", "text": "Text", "label": "Text"}.get(type.lower(), type)
    if t and not t.isalnum():
        raise ValueError("bad control type")
    return {k: v for k, v in (("aid", aid), ("name", name), ("type", t)) if v}


def elements(hwnd: int | None = None, max_nodes: int = 250, seconds: float = 20.0) -> dict:
    """{window: {hwnd,title,class,pid,rect,foreground,framework}, elements: [{aid,rid,name,type,rect,enabled,offscreen,focused,
    toggle?,value?}], total}. Grounded in UI Automation (not pixels). Values of password fields are never read."""
    res = _run_json(_ELEMENTS, {"hwnd": int(hwnd or 0), "max": max(1, min(int(max_nodes), 1000))}, seconds)
    if not res.get("ok"):
        raise UiaError(res.get("code", "ERROR"), res.get("error", "UI Automation failed"), res)
    res["elements"] = [e for e in (res.get("elements") or []) if isinstance(e, dict)]
    return res


def act(action: str, sel: dict, hwnd: int | None = None, *, observed: dict | None = None, value: str = "", expect: dict | None = None,
        wait: float = 2.0, seconds: float = 25.0) -> dict:
    """Do one UIA action on the control `sel` inside window `hwnd`, then re-observe.

    Before acting the control is resolved FRESH inside that window's own process (never a stale handle, never another window)
    and must be unique, visible and enabled. `observed` (an element dict from an earlier elements()) lets it report that the
    control was re-created (`stale`) or `moved` since it was seen - it then acts on the fresh one. After acting it reads the control
    again and, with `expect` = {selector..., prop: name|value|toggle|enabled, equals}, waits up to `wait` s for that postcondition.
    Raises UiaError(code) for NOT_FOUND / AMBIGUOUS / NOT_VISIBLE / DISABLED / NO_PATTERN / PASSWORD_FIELD / READ_ONLY / NO_WINDOW."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {', '.join(ACTIONS)}")
    params = {"hwnd": int(hwnd or 0), "action": action, "sel": sel, "value": str(value or "")[:4000], "wait_ms": int(max(0.0, min(wait, 15.0)) * 1000)}
    if observed:
        params["observed"] = {"rid": observed.get("rid") or "", "rect": observed.get("rect")}
    if expect:
        if expect.get("prop") not in ("name", "value", "toggle", "enabled"):
            raise ValueError("expect.prop must be name, value, toggle or enabled")
        params["expect"] = dict(expect)
    res = _run_json(_ACT, params, seconds)
    if not res.get("ok"):
        raise UiaError(res.get("code", "ERROR"), res.get("error", "UI Automation failed"), res)
    return res


def describe_act(res: dict, action: str, sel: dict) -> str:
    """One honest line for the user/model. Pure."""
    what = sel.get("aid") or sel.get("name")
    parts = [f"{action} on '{what}' via {res.get('how')}"]
    if res.get("stale"):
        parts.append("the control had been re-created since it was observed, so the fresh one was used")
    elif res.get("moved"):
        parts.append("the control had moved since it was observed; acted on its current position")
    exp = res.get("expect")
    if exp is not None:
        parts.append("VERIFIED: expected state seen" if exp.get("met") else f"NOT VERIFIED: expected state not seen (saw {exp.get('seen')})")
    elif not res.get("window_alive", True):
        parts.append("the window closed afterwards")
    else:
        a = res.get("after") or {}
        parts.append("after: " + ", ".join(f"{k}={a[k]}" for k in ("name", "value", "toggle", "enabled") if k in a) if a else "after: control no longer found")
    return "; ".join(parts)

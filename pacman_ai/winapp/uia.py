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

# DPI_NOTE: at 125-150% display scaling a DPI-unaware PowerShell gets UI Automation rectangles in scaled ("logical") pixels,
# while Pakman's mouse clicks in real pixels - a click on a found button landed beside it. Each UIA script makes its own
# PowerShell DPI-aware first (same compiled type, no extra start-up cost). Unproven on a scaled display: CI runs at 100%.
SCRIPT = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();' -Name W -Namespace PM
[void][PM.W]::SetProcessDPIAware()   # real pixels, the same as Pakman's clicks (DPI_NOTE)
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


INTERACTIVE = {"Button", "Hyperlink", "Edit", "CheckBox", "RadioButton", "ComboBox", "MenuItem", "TabItem", "ListItem", "SplitButton",
               "TreeItem", "Slider", "Spinner"}


def from_native(res: dict) -> list[dict]:
    """uia_native elements() answer -> the node dicts uitree.build() takes (interactive, visible controls only). Pure."""
    app = str((res.get("window") or {}).get("title") or "")
    out = []
    for e in res.get("elements") or []:
        if e.get("type") not in INTERACTIVE or e.get("offscreen") or not e.get("rect"):
            continue
        x, y, w, h = e["rect"]
        st = {"showing"} | ({"enabled"} if e.get("enabled") else set()) | ({"focused"} if e.get("focused") else set())
        role = "password text" if e.get("password") else ROLES.get(e["type"].lower(), e["type"].lower())
        out.append({"role": role, "name": str(e.get("name") or ""), "x": x, "y": y, "w": w, "h": h, "app": app, "states": st,
                    "aid": e.get("aid", "")})
    return out


def native_menu(hwnd: int, app: str = "") -> list[dict]:
    """Labels and screen rectangles of a classic Win32 menu bar (not always in the UIA tree), read straight from user32."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.GetMenu.argtypes, u.GetMenu.restype = [wintypes.HWND], wintypes.HMENU
    u.GetMenuItemCount.argtypes = [wintypes.HMENU]
    u.GetMenuStringW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
    u.GetMenuItemRect.argtypes = [wintypes.HWND, wintypes.HMENU, wintypes.UINT, ctypes.POINTER(wintypes.RECT)]
    m = u.GetMenu(hwnd)
    out = []
    if not m:
        return out
    for i in range(min(max(u.GetMenuItemCount(m), 0), 40)):
        buf = ctypes.create_unicode_buffer(256)
        u.GetMenuStringW(m, i, buf, 256, 0x400)                                  # MF_BYPOSITION
        r = wintypes.RECT()
        if buf.value and u.GetMenuItemRect(hwnd, m, i, ctypes.byref(r)):
            out.append({"role": "menu item", "name": buf.value.replace("&", ""), "x": r.left, "y": r.top, "w": r.right - r.left,
                        "h": r.bottom - r.top, "app": app, "states": {"showing", "enabled"}})
    return out


def nodes(max_nodes: int = 400, seconds: float = 8.0, hwnd: int | None = None) -> list[dict]:
    """Controls of the window in front (or `hwnd`): the native UI Automation client first (it types WinForms and other controls
    correctly), plus a classic Win32 menu bar; the older .NET/PowerShell reader only if the native one fails."""
    global last_error
    try:
        res = elements(hwnd, max(int(max_nodes) * 2, 200), seconds)
        found = from_native(res)
        win = res.get("window") or {}
        have = {n["name"] for n in found if n["role"] == "menu item"}
        try:
            found += [n for n in native_menu(int(win.get("hwnd") or 0), str(win.get("title") or "")) if n["name"] not in have]
        except OSError:
            pass
        last_error = ""
        return found[:max_nodes]
    except UiaError as e:
        if e.code == "NO_WINDOW":
            last_error = str(e)
            return []
        last_error = f"native UI Automation: {e.code}: {e}"           # fall through to the .NET reader
    return _nodes_dotnet(max_nodes, seconds, hwnd)


def _nodes_dotnet(max_nodes: int = 400, seconds: float = 8.0, hwnd: int | None = None) -> list[dict]:
    """The older reader: .NET UI Automation through PowerShell. Output is forced to UTF-8 (the console code page mangled 'Größe')."""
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
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();' -Name W -Namespace PMD
[void][PMD.W]::SetProcessDPIAware()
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
    from . import desktop_win as _dw
    _dw.guard_input(_dw.foreground(), "use controls in")          # per-app permissions (winapp/apppolicy.py)
    name64 = base64.b64encode(name.encode("utf-8")).decode("ascii")
    role64 = base64.b64encode(role.encode("utf-8")).decode("ascii")
    script = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$name = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%NAME%'))
$role = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%ROLE%'))
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow(); [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();' -Name W -Namespace PM
[void][PM.W]::SetProcessDPIAware()   # real pixels, the same as Pakman's clicks (DPI_NOTE)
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
# These use the NATIVE UI Automation COM client (winapp/uia_native.py). The .NET client used by nodes()/invoke() above showed
# WinForms controls as untyped panes without patterns on CI-Windows.
ACTIONS = ("invoke", "toggle", "set_value", "focus", "select")


class UiaError(RuntimeError):
    def __init__(self, code: str, message: str, data: dict | None = None):
        super().__init__(message)
        self.code, self.data = code, data or {}


def _native(fn_name: str, *args):
    import os
    if os.name != "nt":
        raise UiaError("UNSUPPORTED", "Windows UI Automation is only available on Windows")
    from . import uia_native
    try:
        return getattr(uia_native, fn_name)(*args)
    except uia_native.Problem as e:
        raise UiaError(e.code, str(e), e.data) from None


def selector(automation_id: str = "", name: str = "", type: str = "") -> dict:
    """A UIA selector: AutomationId first (stable), else the exact name; optionally the control type (Button, Edit, ...)."""
    aid, name, type = str(automation_id or "").strip()[:200], str(name or "").strip()[:200], str(type or "").strip()
    if not aid and not name:
        raise ValueError("give the control's automation id or its exact name")
    t = {"button": "Button", "link": "Hyperlink", "hyperlink": "Hyperlink", "edit": "Edit", "field": "Edit", "text box": "Edit",
         "checkbox": "CheckBox", "check box": "CheckBox", "radio button": "RadioButton", "radiobutton": "RadioButton",
         "combo box": "ComboBox", "combobox": "ComboBox", "menu item": "MenuItem", "menuitem": "MenuItem", "tab": "TabItem",
         "tabitem": "TabItem", "list item": "ListItem", "listitem": "ListItem", "text": "Text", "label": "Text",
         "push button": "Button", "toggle button": "Button", "tool bar button": "Button", "page tab": "TabItem", "entry": "Edit",
         "tree item": "TreeItem", "spin button": "Spinner", "slider": "Slider", "split button": "SplitButton"}.get(type.lower(), type)
    if t and not t.isalnum():
        raise ValueError("bad control type")
    return {k: v for k, v in (("aid", aid), ("name", name), ("type", t)) if v}


def elements(hwnd: int | None = None, max_nodes: int = 250, seconds: float = 20.0) -> dict:
    """{window: {hwnd,title,class,pid,rect,foreground,framework}, elements: [{aid,rid,name,type,rect,enabled,offscreen,focused,
    toggle?,value?}], total}. Grounded in UI Automation (not pixels). Values of password fields are never read."""
    res = _native("elements", int(hwnd or 0), max(1, min(int(max_nodes), 1000)), float(seconds))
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
    if expect:
        if expect.get("prop") not in ("name", "value", "toggle", "enabled"):
            raise ValueError("expect.prop must be name, value, toggle or enabled")
        expect = dict(expect)
    seen = {"rid": observed.get("rid") or "", "rect": observed.get("rect")} if observed else None
    from . import desktop_win as _dw
    _dw.guard_input(int(hwnd or 0) or _dw.foreground(), "use controls in")     # per-app permissions (winapp/apppolicy.py)
    return _native("act", action, dict(sel), int(hwnd or 0), seen, str(value or "")[:4000], expect, max(0.0, min(float(wait), 15.0)), float(seconds))


def element_at(x: int, y: int, seconds: float = 10.0) -> dict:
    """{window: {hwnd,title,pid,...}, element: {...}|None} for a screen point (native UI Automation)."""
    return _native("element_at", int(x), int(y), float(seconds))


def state_of(res: dict) -> dict:
    """A comparable picture of a window's controls from elements(): key -> (type, name, value, toggle, enabled). Pure."""
    out = {}
    for e in res.get("elements") or []:
        key = (e.get("aid") or "") + "|" + (e.get("rid") or "")
        out[key] = (e.get("type"), e.get("name"), e.get("value"), e.get("toggle"), e.get("enabled"))
    return out


def describe_change(before: dict, after: dict | None, title_before: str = "", title_after: str = "", limit: int = 3) -> list[str]:
    """What visibly changed in a window between two state_of() pictures (re-observation after an action). Pure."""
    if after is None:
        return ["the window closed"]
    out = []
    if title_before != title_after and title_after:
        out.append(f"the window title is now '{title_after[:80]}'")
    for k, b in before.items():
        a = after.get(k)
        if a is None or a == b:
            continue
        what = f"{b[0]} '{(b[1] or '')[:40]}'"
        for i, label in ((1, "text"), (2, "value"), (3, "state"), (4, "enabled")):
            if a[i] != b[i]:
                out.append(f"{what}: {label} {str(b[i])[:40]!r} -> {str(a[i])[:40]!r}")
                break
    added = len([k for k in after if k not in before])
    gone = len([k for k in before if k not in after])
    if added or gone:
        out.append(f"{added} control(s) appeared, {gone} disappeared")
    return out[:limit] + ([f"... {len(out) - limit} more change(s)"] if len(out) > limit else [])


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


# ---- blueprint 107: menus, dropdowns and flyouts open as NEW top-level windows
POPUP_CLASSES = {"#32768": "menu", "Xaml_WindowedPopupClass": "flyout", "Windows.UI.Core.CoreWindow": "flyout",
                 "DropDown": "dropdown", "ComboLBox": "dropdown list", "Popup": "popup", "tooltips_class32": ""}


def top_windows(pid: int | None = None) -> dict[int, tuple[str, str]]:
    """{hwnd: (class, title)} of visible top-level windows (of one process, when pid is given)."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    out: dict[int, tuple[str, str]] = {}
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(h, _lp):
        if u.IsWindowVisible(h):
            if pid is not None:
                p = wintypes.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(p))
                if int(p.value) != int(pid):
                    return True
            c, t = ctypes.create_unicode_buffer(128), ctypes.create_unicode_buffer(256)
            u.GetClassNameW(h, c, 128)
            u.GetWindowTextW(h, t, 256)
            out[int(h)] = (c.value, t.value)
        return True
    u.EnumWindows(proto(each), 0)
    return out


def opened_popups(before: dict, after: dict) -> list[dict]:
    """Windows that appeared between two top_windows() snapshots and look like a menu / flyout / dropdown. Pure."""
    found = []
    for h in after.keys() - before.keys():
        cls, title = after[h]
        kind = POPUP_CLASSES.get(cls)
        if kind == "":
            continue                                              # a tooltip is not something to act in
        found.append({"hwnd": h, "class": cls, "title": title, "kind": kind or "window"})
    return found


def menu_path(path) -> list[str]:
    """'File > Save As...' / 'View → Zoom → Zoom in' -> ['File', 'Save As...']. Pure."""
    import re as _re
    items = [x.strip() for x in (_re.split(r"\s*(?:>|→|»)\s*", path) if isinstance(path, str) else list(path or [])) if str(x).strip()]
    if not items:
        raise ValueError("which menu? e.g. 'File > Save As'")
    if len(items) > 6:
        raise ValueError("that menu path is too deep (6 levels at most)")
    return [str(x)[:120] for x in items]


def menu(path, hwnd: int | None = None, wait: float = 3.0, seconds: float = 30.0) -> dict:
    """Blueprint 107: open a menu path in a window through UI Automation (classic Win32 menu bars, WinForms/WPF/WinUI menus),
    expanding each level and pressing the last item, then report the menus closing and any NEW window (a dialog) that opened.
    Everything is resolved fresh inside that window's own process; on any failure the menus it opened are closed again."""
    items = menu_path(path)
    from . import desktop_win as _dw
    _dw.guard_input(int(hwnd or 0) or _dw.foreground(), "use menus in")           # per-app permissions (winapp/apppolicy.py)
    return _native("menu", int(hwnd or 0), items, max(0.5, min(float(wait), 10.0)), float(seconds))


def describe_menu(res: dict) -> str:
    """One honest line. Pure."""
    path = " > ".join(res.get("path") or [])
    if res.get("how") == "expand":
        return f"Opened the menu {path} (it is open now; say what to pick in it)."
    out = f"Chose {path} ({res.get('how')})."
    if res.get("menus_open"):
        out += " A menu is still open, so it may not have taken effect."
    if res.get("new_windows"):
        out += " It opened: " + "; ".join(f"'{w['title'] or w['class']}' (window {w['hwnd']})" for w in res["new_windows"][:3]) + \
               " - act inside it with ui.act window=<that number>."
    if not res.get("window_alive", True):
        out += " The window closed."
    return out

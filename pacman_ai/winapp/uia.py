"""Windows UI Automation: what buttons, links and fields are in the window in front, and exactly where. This is what lets Pakman click
"Save" by name instead of guessing pixels from a screenshot. Uses the .NET UIAutomation client through PowerShell (nothing to install).
`parse` is pure (JSON text -> node dicts) so it is tested without Windows."""
from __future__ import annotations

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
$h = [PM.W]::GetForegroundWindow()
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


def nodes(max_nodes: int = 400, seconds: float = 8.0) -> list[dict]:
    try:
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", SCRIPT.replace("%MAX%", str(int(max_nodes)))],
                           capture_output=True, text=True, encoding="utf-8", timeout=seconds, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse(r.stdout) if r.returncode == 0 else []

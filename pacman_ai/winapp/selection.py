"""The text you have SELECTED in the window you're working in ("copy this into notepad", "read this to me", "what is this").

Read through UI Automation's TextPattern (GetSelection) - the app tells us its own selection - so the clipboard is never touched
and nothing goes into clipboard history. Password boxes are never read. The window is the one you are working in: when Pakman's
own window is in front (you typed the request there), the one behind it (core/observe.user_window).
`parse` is pure and unit-tested; the real read is CI-Windows (tests/test_selection_win.py)."""
from __future__ import annotations

import base64
import json
import subprocess

from ..compat import CREATE_NO_WINDOW

SCRIPT = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$h = [IntPtr]%HWND%
if ($h -eq [IntPtr]::Zero) { '{}'; exit }
$root = $A::FromHandle($h)
$cond = New-Object System.Windows.Automation.PropertyCondition($A::IsTextPatternAvailableProperty, $true)
$found = $root.FindAll([System.Windows.Automation.TreeScope]::Subtree, $cond)
$res = @{ text = ''; source = ''; checked = $found.Count }
for ($i = 0; $i -lt [Math]::Min($found.Count, 60); $i++) {
  $e = $found.Item($i)
  try { if ($e.Current.IsPassword) { continue } } catch { continue }
  try {
    $tp = $e.GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern)
    $parts = @(); foreach ($r in $tp.GetSelection()) { $t = $r.GetText(%MAX%); if ($t) { $parts += $t } }
    $txt = ($parts -join "`n")
    if ($txt.Trim().Length -gt 0) {
      $res.text = $txt; $res.source = ($e.Current.ControlType.ProgrammaticName.Replace('ControlType.', '') + ' ' + $e.Current.Name).Trim(); break
    }
  } catch { }
}
$res | ConvertTo-Json -Compress
"""


def parse(out: str, max_chars: int = 4000) -> dict:
    """PowerShell's JSON -> {'text', 'source', 'checked'}; anything unreadable is 'nothing selected'."""
    try:
        d = json.loads((out or "").strip().splitlines()[-1]) if (out or "").strip() else {}
    except (ValueError, IndexError):
        d = {}
    text = str(d.get("text") or "").replace("\r\n", "\n").replace("\u200b", "")
    return {"text": text[:max_chars], "source": str(d.get("source") or ""), "checked": int(d.get("checked") or 0)}


def read(hwnd: int, max_chars: int = 4000, seconds: float = 12.0) -> dict:
    # UTF-8 both ways: PowerShell otherwise writes the OEM code page and Python read it as ANSI, so selected text like
    # "café – naïve" or any non-Latin script came back garbled or as '?' (uia.py and findtext already did this)
    script = "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + \
        SCRIPT.replace("%HWND%", str(int(hwnd or 0))).replace("%MAX%", str(int(max_chars)))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=seconds,
                       creationflags=CREATE_NO_WINDOW)
    return parse(r.stdout, max_chars)


def selected_text(max_chars: int = 4000, hwnd: int | None = None, reader=None, window=None) -> str:
    """The selected text in the window you're working in, '' when nothing is selected (or it can't be read)."""
    from ..core.observe import user_window
    h = int(hwnd or 0) or (window or user_window)()
    if not h:
        return ""
    try:
        return (reader or read)(h, max_chars)["text"]
    except (OSError, subprocess.SubprocessError):
        return ""


def describe(max_chars: int = 4000, hwnd: int | None = None, reader=None, window=None, title_of=None) -> str:
    from ..core.observe import user_window
    h = int(hwnd or 0) or (window or user_window)()
    if not h:
        raise RuntimeError("there's no window to read a selection from")
    got = (reader or read)(h, max_chars)
    if title_of is None:
        from . import desktop_win
        title_of = lambda hh: next((t for w, t in desktop_win._windows() if w == hh), "that window")   # noqa: E731
    if not got["text"].strip():
        raise RuntimeError(f"nothing is selected in '{title_of(h)}' (or that app doesn't share its selection) - highlight the text first")
    return got["text"]

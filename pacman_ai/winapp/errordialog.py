"""'What does this error mean?' for the Windows error box in front (blueprint 78/405): read the dialog through UI Automation
(title, message text, buttons - grounded, not OCR guesses), recognise common Windows errors and say what to do.

Pakman never presses the dialog's buttons from here; it explains and suggests. Dialog text comes from other programs and is
DATA: it's matched against known patterns and shown, never followed as instructions. `explain_windows_error` is pure and is
also used by error.explain for pasted error text."""
from __future__ import annotations

import re

READ_PS = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();' -Name W -Namespace PED
$AE = [System.Windows.Automation.AutomationElement]
$w = $AE::FromHandle([PED.W]::GetForegroundWindow())
$ct = { param($t) New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::$t) }
$texts = @($w.FindAll([System.Windows.Automation.TreeScope]::Descendants, (& $ct 'Text')) | Select-Object -First 30 | ForEach-Object { [string]$_.Current.Name })
# Classic dialogs (MessageBox, #32770): the message is a Win32 'Static' child; read it directly too, UIA doesn't always expose it
Add-Type -TypeDefinition @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class PakmanDlgText {
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EnumProc f, IntPtr l);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  public static string[] Statics(IntPtr parent) {
    var list = new List<string>();
    EnumChildWindows(parent, (h, l) => { var c = new StringBuilder(64); GetClassName(h, c, 64);
      if (c.ToString() == "Static" && list.Count < 30) { var t = new StringBuilder(2048); GetWindowText(h, t, 2048); if (t.Length > 0) list.Add(t.ToString()); }
      return true; }, IntPtr.Zero);
    return list.ToArray(); }
}
'@
$texts += @([PakmanDlgText]::Statics([PakmanDlgText]::GetForegroundWindow()))
$buttons = @($w.FindAll([System.Windows.Automation.TreeScope]::Descendants, (& $ct 'Button')) | Select-Object -First 12 | ForEach-Object { [string]$_.Current.Name })
@{ title = [string]$w.Current.Name; cls = [string]$w.Current.ClassName; process = [int]$w.Current.ProcessId; texts = $texts; buttons = $buttons } | ConvertTo-Json -Compress -Depth 3
"""

# (pattern, plain meaning, what to do) - checked in order, first match wins
KNOWN: list[tuple[str, str, str]] = [
    (r"(msvcp|vcruntime|msvcr|concrt|mfc)\d+[\w_]*\.dll",
     "The program needs Microsoft's Visual C++ runtime files, and they're missing.",
     "Install the latest Microsoft Visual C++ Redistributable (x64, and x86 for 32-bit programs): "
     "winget install --id Microsoft.VCRedist.2015+.x64 -e. Then start the program again."),
    (r"d3dx9_\d+\.dll|xinput1_\d\.dll|x3daudio",
     "The program (usually a game) needs old DirectX files that newer Windows doesn't include.",
     "Install the DirectX End-User Runtime from Microsoft (winget install --id Microsoft.DirectX -e), then retry."),
    (r"\.dll (?:was not found|is missing)|specified module could not be found|code execution cannot proceed",
     "A file the program depends on is missing or damaged.",
     "Reinstall or repair the program (Settings > Apps > Installed apps > the app > Modify/Repair)."),
    (r"0xc000007b|unable to start correctly",
     "The program couldn't start - usually 32-bit and 64-bit files are mixed up, or a runtime is damaged.",
     "Reinstall the program and the Visual C++ Redistributables (both x86 and x64)."),
    (r"side-by-side configuration is incorrect",
     "Windows couldn't find the exact runtime version the program was built for.",
     "Install the Visual C++ Redistributables (x86 and x64), then reinstall the program."),
    (r"\.net framework|\.net runtime|you must install or update \.net|hostfxr",
     "The program needs a version of .NET that isn't installed.",
     "Install the version it names (e.g. winget install --id Microsoft.DotNet.DesktopRuntime.8 -e), or use the link the dialog offers."),
    (r"this app can'?t run on your pc",
     "That program isn't made for this version of Windows (wrong processor type, or S mode blocks it).",
     "Get the version for your PC from the publisher's site; if Windows is in S mode, only Store apps run."),
    (r"windows protected your pc|smartscreen",
     "Microsoft Defender SmartScreen stopped an unrecognised program from starting.",
     "Only continue if you trust where it came from - I can check it first: 'is <file> safe?'"),
    (r"access (?:is )?denied|you don'?t (?:currently )?have permission|requires elevation|operation requires elevation",
     "Windows blocked it because of permissions.",
     "If it's your own file, check it isn't open in another program or read-only. If it needs administrator rights, "
     "run that one program as administrator - Pakman won't do that without asking you."),
    (r"(?:being )?used by another (?:process|program)|file is in use|it is being used by",
     "Another program has that file open, so Windows won't change it.",
     "Close the program that has it open (often Word/Excel or a preview pane), then try again."),
    (r"not enough (?:disk )?space|disk is full|insufficient (?:disk )?space|0x80070070",
     "The drive is full.",
     "Free some space - say 'what can I clean up' and I'll show what's safe to remove."),
    (r"out of memory|not enough memory|insufficient (?:system )?resources",
     "The PC ran out of memory for that.",
     "Close programs you're not using (say 'what's using my memory'), then try again."),
    (r"windows cannot find|cannot find the (?:file|path)|the system cannot find the (?:file|path)",
     "Windows can't find the file or program it was asked to open - it was moved, renamed or deleted.",
     "Check the path, or reinstall the program if a shortcut points to something that's gone."),
    (r"not responding",
     "The program stopped responding (frozen).",
     "Wait a little in case it's busy; if it stays frozen, close it (you may lose unsaved work)."),
    (r"the parameter is incorrect|0x80070057",
     "Windows rejected a setting or value it was given - often a damaged drive or a bad file name.",
     "Retry; if it's a drive, check it for errors in its Properties > Tools > Check."),
    (r"bad image|is either not designed to run on windows or it contains an error",
     "A program file is damaged.",
     "Reinstall the program it names; if it's a Windows file, an administrator can run 'sfc /scannow'."),
    (r"(?:certificate|security certificate).*(?:expired|not trusted|invalid)|err_cert",
     "A website's security certificate isn't valid, so the connection may not be private.",
     "Check your PC's date and time first; otherwise don't enter passwords there."),
]


def explain_windows_error(text: str) -> tuple[str, str] | None:
    low = " ".join(str(text or "").lower().split())
    for pat, meaning, todo in KNOWN:
        if re.search(pat, low):
            return meaning, todo
    return None


def describe(d: dict) -> str:
    title = " ".join(str(d.get("title") or "").split())[:100]
    texts = list(dict.fromkeys(" ".join(str(t).split()) for t in (d.get("texts") or []) if str(t).strip()))   # UIA + Win32 may both see it
    message = " ".join(t for t in texts if t and t != title)[:600]
    buttons = [b for b in (d.get("buttons") or []) if b and b.lower() not in ("close", "minimize", "maximize")][:6]
    if not (message or title):
        return "I can't read the window in front. Bring the error box to the front and ask again."
    found = explain_windows_error(f"{title} {message}")
    lines = [f"The window says ({title or 'no title'}): \"{message[:400]}\"" if message else f"The window in front is '{title}'."]
    if found:
        lines += [f"What it means: {found[0]}", f"What to do: {found[1]}"]
    else:
        lines.append("I don't recognise this exact error. Search for the exact message, or tell me what you were doing and I'll dig in.")
    if buttons:
        lines.append("Its buttons: " + ", ".join(buttons) + ". I won't press them for you - choose yourself.")
    return "\n".join(lines)


def read_front(runner=None) -> str:
    from . import winps
    d = winps.run_json(READ_PS, {}, timeout=20, runner=runner) or {}
    d["texts"], d["buttons"] = winps.as_list(d.get("texts")), winps.as_list(d.get("buttons"))
    return describe(d)

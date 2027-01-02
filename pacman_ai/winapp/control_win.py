"""Windows system control: exact volume, window layout (snap/maximize/minimize), lock, screen off, power, brightness, Wi-Fi and Bluetooth.

Uses only ctypes and PowerShell (nothing to install). Every function either does the thing or raises RuntimeError with a plain reason
(for example "this PC's screen doesn't support software brightness"), so Pakman never claims something happened when it didn't."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time

from ..compat import CREATE_NO_WINDOW
from . import desktop_win as dw


def _need() -> None:
    if os.name != "nt":
        raise RuntimeError("this only works on Windows")


def _ps(script: str, timeout: float = 25) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, creationflags=CREATE_NO_WINDOW)


# ------------------------------------------------------------------------------------------------- exact volume
_VOL_CS = r'''
using System; using System.Runtime.InteropServices;
[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IAudioEndpointVolume {
  int _0(); int _1(); int _2(); int _3();
  int SetMasterVolumeLevelScalar(float f, Guid g); int _5();
  int GetMasterVolumeLevelScalar(out float f);
  int _7(); int _8(); int _9(); int _10();
  int SetMute([MarshalAs(UnmanagedType.Bool)] bool m, Guid g);
  int GetMute(out bool m);
}
[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDevice { int Activate(ref Guid id, int ctx, IntPtr p, out IAudioEndpointVolume v); }
[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMMDeviceEnumerator { int _0(); int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice d); }
[ComImport, Guid("BCDE0395-E52F-44F3-9B8E-E9E8E9B7A4A1")] class MMDeviceEnumeratorComObject { }
public class PkVol {
  static IAudioEndpointVolume V() {
    var e = new MMDeviceEnumeratorComObject() as IMMDeviceEnumerator; IMMDevice d; e.GetDefaultAudioEndpoint(0, 1, out d);
    Guid g = typeof(IAudioEndpointVolume).GUID; IAudioEndpointVolume v; d.Activate(ref g, 23, IntPtr.Zero, out v); return v; }
  public static float Get() { float f; V().GetMasterVolumeLevelScalar(out f); return f; }
  public static void Set(float f) { V().SetMasterVolumeLevelScalar(f, Guid.Empty); }
  public static bool Muted() { bool m; V().GetMute(out m); return m; }
  public static void Mute(bool m) { V().SetMute(m, Guid.Empty); }
}
'''


def _vol_script(body: str) -> str:
    return f"Add-Type -TypeDefinition @'\n{_VOL_CS}\n'@ -ErrorAction Stop; {body}"


def get_volume() -> int:
    """The master volume as 0-100, read from Windows itself."""
    _need()
    r = _ps(_vol_script("[Math]::Round([PkVol]::Get()*100)"))
    m = re.search(r"\d+", r.stdout or "")
    if r.returncode or not m:
        raise RuntimeError("couldn't read the volume (is an audio device present?)")
    return int(m.group(0))


def set_volume(level: int) -> int:
    _need()
    level = max(0, min(100, int(level)))
    r = _ps(_vol_script(f"[PkVol]::Set({level}/100.0)"))
    if r.returncode:
        raise RuntimeError("couldn't set the volume (is an audio device present?)")
    return level


def is_muted() -> bool:
    _need()
    r = _ps(_vol_script("[PkVol]::Muted()"))
    if r.returncode or not (r.stdout or "").strip():
        raise RuntimeError("couldn't read mute (is an audio device present?)")
    return (r.stdout or "").strip().lower().startswith("t")


def set_mute(on: bool) -> bool:
    _need()
    r = _ps(_vol_script(f"[PkVol]::Mute(${'true' if on else 'false'})"))
    if r.returncode:
        raise RuntimeError("couldn't change mute (is an audio device present?)")
    return on


def volume(action: str, level: int = 50, api=None) -> str:
    """up | down | mute | unmute | set (exact) | get, read back from Windows after every change.
    `api` (get, set, muted, mute) lets unit tests pass a labelled fake of the Windows endpoint."""
    get, put, muted, mute = api or (get_volume, set_volume, is_muted, set_mute)
    a = action.lower()
    if a not in ("up", "down", "mute", "unmute", "set", "get"):
        raise ValueError("action must be up, down, mute, unmute, set or get")
    try:
        if a == "get":
            return f"volume is {get()}%" + (" (muted)" if muted() else "")
        if a in ("mute", "unmute"):
            mute(a == "mute")
            now = muted()
            if now != (a == "mute"):
                return f"I asked Windows to {a}, but it still reads as {'muted' if now else 'not muted'}."
            return ("muted" if now else "unmuted") + " (checked)"
        want = max(0, min(100, int(level))) if a == "set" else max(0, min(100, get() + (10 if a == "up" else -10)))
        put(want)
        got = get()
        if abs(got - want) > 1:
            return f"I set the volume to {want}%, but Windows reads back {got}%."
        note = " (still muted - say 'unmute')" if got > 0 and muted() else ""
        return (f"volume {a}: {got}%" if a in ("up", "down") else f"volume set to {got}%") + " (checked)" + note
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        if a in ("get", "mute", "unmute"):
            raise RuntimeError(f"couldn't reach Windows' volume control to {a}"
                               + (" (the mute key is a toggle, so I won't press it blind)" if a != "get" else "")) from None
        return dw.volume(a, level) + " - by volume keys; Windows' volume control didn't answer, so I couldn't check the result"


# ------------------------------------------------------------------------------------------------- window layout
class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _work_area() -> tuple[int, int, int, int]:
    r = _RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)         # SPI_GETWORKAREA: the screen minus the taskbar
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def snap_geometry(action: str, work: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x, y, w, h = work
    return {"left": (x, y, w // 2, h), "right": (x + w // 2, y, w - w // 2, h), "top": (x, y, w, h // 2), "bottom": (x, y + h // 2, w, h - h // 2),
            "center": (x + w // 6, y + h // 6, w * 2 // 3, h * 2 // 3)}[action]


def _rect(hwnd) -> tuple[int, int, int, int]:
    r = _RECT()
    ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _wait(cond, secs: float = 2.0) -> bool:
    end = time.time() + secs
    while True:
        if cond():
            return True
        if time.time() > end:
            return False
        time.sleep(0.1)


def _monitor(hwnd) -> int:
    f = ctypes.windll.user32.MonitorFromWindow
    f.restype = ctypes.c_void_p
    return int(f(ctypes.c_void_p(hwnd), 2) or 0)                       # MONITOR_DEFAULTTONEAREST


def window(action: str, title: str = "") -> str:
    """maximize | restore | minimize | fullscreen | left | right | top | bottom | center. Blank title = the window in front."""
    _need()
    u = ctypes.windll.user32
    a = action.strip().lower().replace("full screen", "fullscreen").replace("snap ", "").replace("maximise", "maximize")
    if title.strip():
        hwnd = dw._find(title)
    else:                                                # 'maximise this': the window you're working in, not Pakman's own
        from ..core.observe import user_window
        hwnd = user_window() or dw.foreground()
    if not hwnd:
        raise RuntimeError("no window to move")
    name = (title or _title_of(hwnd) or "that window").strip()
    short_name = re.split(r"\s+[-|\u2013\u2014]\s+", name)[-1][:40] if not title else title
    if a in ("close",):
        if re.search(r"\bpak ?man\b", _title_of(hwnd), re.I) and not title:
            return "That's my own window - tell me which app to close."
        u.PostMessageW(hwnd, 0x0010, 0, 0)                          # WM_CLOSE: the app closes itself (and asks about unsaved work)
        if _wait(lambda: not u.IsWindow(ctypes.c_void_p(hwnd)), 2.5):
            return f"Closed {short_name}."
        return f"Asked {short_name} to close, but it's still open - it may be asking you to save something."
    if a in ("monitor", "other monitor", "next monitor", "other screen"):
        if u.GetSystemMetrics(80) < 2:                              # SM_CMONITORS
            return "You only have one screen connected, so there's nowhere to move it."
        before = _monitor(hwnd)
        u.ShowWindow(hwnd, 9)
        u.SetForegroundWindow(hwnd)
        dw.press_key("win+shift+right")                            # Windows' own "move to the next display"
        if _wait(lambda: _monitor(hwnd) != before, 2.0):
            return f"Moved {short_name} to your other screen."
        return f"I pressed Windows' move-to-next-screen keys, but {short_name} is still on the same screen."
    if a == "maximize" or a == "fullscreen":
        u.ShowWindow(hwnd, 3)
    elif a == "minimize":
        u.ShowWindow(hwnd, 6)
    elif a == "restore":
        u.ShowWindow(hwnd, 9)
    elif a in ("left", "right", "top", "bottom", "center"):
        u.ShowWindow(hwnd, 9)
        x, y, w, h = snap_geometry(a, _work_area())
        u.SetWindowPos(hwnd, 0, x, y, w, h, 0x0004 | 0x0040)         # SWP_NOZORDER | SWP_SHOWWINDOW
    else:
        raise ValueError("choose: maximize, restore, minimize, fullscreen, left, right, top, bottom, center, monitor, close")
    said = {"maximize": "Made {n} full size.", "fullscreen": "Made {n} full size.", "minimize": "Minimized {n}.", "restore": "Restored {n}.",
            "left": "Put {n} on the left.", "right": "Put {n} on the right.", "top": "Put {n} on the top half.", "bottom": "Put {n} on the bottom half.",
            "center": "Centered {n}."}[a]
    if not _wait(lambda: _arranged(u, hwnd, a), 1.5):              # read the window's state back before saying it happened
        return f"I asked Windows to {a} {short_name}, but the window didn't change (the app may not allow resizing)."
    return said.format(n=short_name)


def _arranged(u, hwnd, a: str) -> bool:
    h = ctypes.c_void_p(hwnd)
    if a in ("maximize", "fullscreen"):
        return bool(u.IsZoomed(h))
    if a == "minimize":
        return bool(u.IsIconic(h))
    if a == "restore":
        return not u.IsIconic(h) and not u.IsZoomed(h)
    want = snap_geometry(a, _work_area())
    got = _rect(hwnd)
    return all(abs(g - w) <= 24 for g, w in zip(got, want))         # Windows 10/11 add invisible resize borders (~7 px each side)


def _title_of(hwnd) -> str:
    try:
        u = ctypes.windll.user32
        n = u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value
    except Exception:  # noqa: BLE001
        return ""


def side_by_side(left: str, right: str) -> str:
    """'put chrome on the left and discord on the right'"""
    a, b = window("left", left), window("right", right)
    if a.startswith("Put ") and b.startswith("Put "):                 # both read back where they should be
        return f"Put {left} on the left and {right} on the right."
    return f"{a} {b}"


def active_title() -> str:
    _need()
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def running() -> str:
    act = active_title()
    return (f"Active window: {act}\n" if act else "") + "Open windows:\n" + dw.list_windows()


def show_desktop() -> str:
    dw.press_key("win+d")
    return "showing the desktop"


def workspace(n: int) -> str:
    """Windows can step between virtual desktops, but not jump to a number: move there from desktop 1."""
    n = int(n)
    if not 1 <= n <= 20:
        raise ValueError("workspace 1-20")
    for _ in range(n - 1):
        dw.press_key("ctrl+win+right")
    return f"moved right {n - 1} desktop(s)"


# ------------------------------------------------------------------------------------------------- screen and power
def lock() -> str:
    _need()
    if not ctypes.windll.user32.LockWorkStation():
        raise RuntimeError("couldn't lock the screen")
    return "screen locked"


def screen_off() -> str:
    _need()
    ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)            # WM_SYSCOMMAND / SC_MONITORPOWER / off
    return "screen off (move the mouse to wake it)"


def power(action: str, minutes: float = 0) -> str:
    """minutes > 0 (shutdown/restart only): Windows' own timer (`shutdown /t`), which shows a notice and is cancelled by
    'cancel shutdown' (shutdown /a). At most 24 hours."""
    _need()
    a = action.lower()
    timed = a in ("reboot", "restart", "shutdown", "poweroff")
    secs = int(max(0.0, min(float(minutes or 0), 24 * 60)) * 60) if timed else 0
    if minutes and not timed:
        raise ValueError("only shutdown and restart can be scheduled with a delay")
    wait = str(secs or 15)
    argv = {"suspend": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], "sleep": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            "reboot": ["shutdown", "/r", "/t", wait], "restart": ["shutdown", "/r", "/t", wait],
            "shutdown": ["shutdown", "/s", "/t", wait], "poweroff": ["shutdown", "/s", "/t", wait], "logout": ["shutdown", "/l"]}.get(a)
    if not argv:
        raise ValueError("suspend, reboot, shutdown or logout")
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    if secs:
        at = time.strftime("%H:%M", time.localtime(time.time() + secs))
        return f"{a} scheduled in {secs // 60} minute(s), at about {at} (say 'cancel shutdown' to stop it)"
    extra = " in 15 seconds (say 'cancel shutdown' to stop it)" if timed else ""
    return f"{a} requested{extra}"


def cancel_shutdown() -> str:
    _need()
    r = subprocess.run(["shutdown", "/a"], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return "shutdown cancelled" if r.returncode == 0 else "no shutdown was pending"


def brightness(action: str, level: int = 50) -> str:
    _need()
    a = action.lower()
    cur = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop).CurrentBrightness")
    m = re.search(r"\d+", cur.stdout or "")
    if cur.returncode or not m:
        raise RuntimeError("this screen doesn't support software brightness (desktop monitors usually don't; use the buttons on the monitor)")
    now = int(m.group(0))
    target = {"up": now + 10, "down": now - 10}.get(a, int(level))
    target = max(1, min(100, target))
    r = _ps(f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods).WmiSetBrightness(1,{target})")
    if r.returncode:
        raise RuntimeError("couldn't change the brightness")
    back = re.search(r"\d+", _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness").stdout or "")
    if back and abs(int(back.group(0)) - target) > 5 and target != now:      # panels round to their own steps: allow a little
        return f"I asked for {target}% brightness, but the screen reads back {back.group(0)}% (it may have its own limits)."
    return f"brightness set to {target}%" + (" (checked)" if back else "")


_RADIO_PS = r'''
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { $_.Kind -eq '%KIND%' }
if (-not $r) { Write-Output 'NORADIO'; exit 3 }
$r = @($r)[0]
$st = Await ($r.SetStateAsync('%STATE%')) ([Windows.Devices.Radios.RadioAccessStatus])
Start-Sleep -Milliseconds 400
Write-Output ('RESULT ' + $st + ' ' + $r.State)
'''


def parse_radio(out: str, want_on: bool, label: str) -> str:
    """'RESULT <access> <state>' -> what to tell you. Windows' answer is checked, and the radio's state is read back."""
    import re as _re
    if "NORADIO" in out:
        raise RuntimeError(f"this PC has no {label} adapter")
    m = _re.search(r"RESULT (\w+) (\w+)", out or "")
    if not m:
        raise RuntimeError(f"couldn't switch {label} {'on' if want_on else 'off'} from here; open Windows Settings to do it")
    access, state = m.group(1), m.group(2)
    if access != "Allowed":
        why = {"DeniedByUser": "you turned off apps' access to radios (Settings > Privacy > Radios)",
               "DeniedBySystem": "Windows doesn't allow it right now (Airplane mode, or a policy)"}.get(access, access)
        raise RuntimeError(f"Windows refused to switch {label} {'on' if want_on else 'off'}: {why}")
    if (state == "On") != want_on:
        raise RuntimeError(f"Windows accepted the request but {label} still reads as {state.lower()}")
    return f"{label} {'on' if want_on else 'off'} (checked)"


def _radio(kind: str, on: bool, label: str) -> str:
    _need()
    r = _ps(_RADIO_PS.replace("%KIND%", kind).replace("%STATE%", "On" if on else "Off"), timeout=40)
    return parse_radio((r.stdout or "").strip(), on, label)


def wifi(on: bool) -> str:
    return _radio("WiFi", on, "Wi-Fi")


def bluetooth(on: bool) -> str:
    return _radio("Bluetooth", on, "Bluetooth")


THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def theme(mode: str, reg=None) -> str:
    """Dark or light mode for Windows and apps (two per-user settings; nothing needs admin and it's undone the same way).
    mode: dark | light | toggle | status. `reg` is winreg (tests pass a fake)."""
    if reg is None:
        import winreg as reg
    mode = str(mode or "").lower().strip()
    access = reg.KEY_READ if mode in ("status", "which", "") else reg.KEY_READ | reg.KEY_SET_VALUE
    with reg.OpenKey(reg.HKEY_CURRENT_USER, THEME_KEY, 0, access) as k:
        try:
            light = int(reg.QueryValueEx(k, "AppsUseLightTheme")[0]) == 1
        except OSError:
            light = True
        if mode in ("status", "which", ""):
            return "Windows is in " + ("light" if light else "dark") + " mode."
        want_light = {"light": True, "dark": False, "toggle": not light}.get(mode)
        if want_light is None:
            raise ValueError("say dark, light or toggle")
        if want_light == light:
            return "Windows is already in " + ("light" if light else "dark") + " mode."
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            reg.SetValueEx(k, name, 0, reg.REG_DWORD, 1 if want_light else 0)
    try:                                                                  # tell open windows the theme changed (WM_SETTINGCHANGE "ImmersiveColorSet")
        HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x001A, 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "ImmersiveColorSet", SMTO_ABORTIFHUNG, 2000, None)
    except Exception:  # noqa: BLE001
        pass
    return "Switched Windows to " + ("light" if want_light else "dark") + " mode."


# ------------------------------------------------------------------------------------------------- per-app volume (Volume Mixer)
APPVOL_CS = r'''
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
namespace PakmanAudio {
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumeratorCom {}
  [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator { int NotImpl1(); [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice dev); }
  [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice { [PreserveSig] int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o); }
  [Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionManager2 { int NotImpl1(); int NotImpl2(); [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator e); }
  [Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionEnumerator { [PreserveSig] int GetCount(out int n); [PreserveSig] int GetSession(int i, out IAudioSessionControl2 s); }
  [Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioSessionControl2 {
    int NotImpl0(); int NotImpl1(); int NotImpl2(); int NotImpl3(); int NotImpl4(); int NotImpl5(); int NotImpl6(); int NotImpl7(); int NotImpl8();
    int NotImpl9(); int NotImpl10(); [PreserveSig] int GetProcessId(out uint pid); }
  [Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface ISimpleAudioVolume {
    [PreserveSig] int SetMasterVolume(float level, ref Guid ctx); [PreserveSig] int GetMasterVolume(out float level);
    [PreserveSig] int SetMute(bool mute, ref Guid ctx); [PreserveSig] int GetMute(out bool mute); }
  public static class Mixer {
    public static List<string> Fix(string[] names, bool apply) {
      var outp = new List<string>();
      try {
      var en = (IMMDeviceEnumerator)(new MMDeviceEnumeratorCom());
      IMMDevice dev; int endpoint = en.GetDefaultAudioEndpoint(0, 1, out dev);
      if (endpoint != 0 || dev == null) { outp.Add("ERR no default speaker"); return outp; }
      var iid = typeof(IAudioSessionManager2).GUID; object o;
      int activated = dev.Activate(ref iid, 23, IntPtr.Zero, out o);
      if (activated != 0 || o == null) { outp.Add("ERR speaker audio session manager unavailable"); return outp; }
      IAudioSessionEnumerator se;
      if (((IAudioSessionManager2)o).GetSessionEnumerator(out se) != 0 || se == null) {
        outp.Add("ERR speaker audio sessions unavailable"); return outp;
      }
      int n; se.GetCount(out n);
      for (int i = 0; i < n; i++) {
        IAudioSessionControl2 c; se.GetSession(i, out c); uint pid; c.GetProcessId(out pid);
        string pname = ""; try { pname = Process.GetProcessById((int)pid).ProcessName; } catch {}
        bool ours = false; foreach (var nm in names) if (pname.ToLower().Contains(nm)) ours = true;
        if (!ours) continue;
        var v = (ISimpleAudioVolume)c; float lv; bool mu; v.GetMasterVolume(out lv); v.GetMute(out mu);
        outp.Add(pname + "\t" + lv.ToString("0.00", System.Globalization.CultureInfo.InvariantCulture) + "\t" + mu);
        if (apply && (mu || lv < 0.5f)) { var g = Guid.Empty; v.SetMute(false, ref g); v.SetMasterVolume(1.0f, ref g); outp.Add("FIXED\t" + pname); }
      }
      } catch (Exception ex) {
        outp.Add("ERR speaker audio session manager unavailable: " + ex.GetType().Name);
      }
      return outp;
    }
  }
}
'''


def app_volume(apply: bool = True, names=("pakman", "powershell"), run=subprocess.run) -> dict:
    """Pakman's own entries in the Windows Volume Mixer: are they muted or turned down? (and fix them when apply=True)
    {"sessions": [(name, level, muted)], "fixed": [names], "error": ""}. Only Pakman's own entries are ever touched."""
    ps = ("$ErrorActionPreference='Stop'; Add-Type -TypeDefinition @'\n" + APPVOL_CS + "\n'@; "
          f"[PakmanAudio.Mixer]::Fix(@({','.join(repr(n) for n in names)}), ${'true' if apply else 'false'}) | ForEach-Object {{ $_ }}")
    try:
        r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True, text=True, timeout=40, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return {"sessions": [], "fixed": [], "error": str(e)[:200]}
    return parse_app_volume(r.stdout, "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["failed"])[-1][:200])


def parse_app_volume(out: str, error: str = "") -> dict:
    res: dict = {"sessions": [], "fixed": [], "error": error}
    for line in (out or "").splitlines():
        p = line.strip().split("\t")
        if p[0] == "FIXED" and len(p) > 1:
            res["fixed"].append(p[1])
        elif p[0].startswith("ERR"):
            res["error"] = p[0][4:]
        elif len(p) == 3:
            try:
                res["sessions"].append((p[0], float(p[1]), p[2].strip().lower() == "true"))
            except ValueError:
                pass
    return res

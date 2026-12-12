"""Administrator actions through Windows' own "Do you want to allow this app to make changes to your device?" prompt (UAC).

Pakman runs WITHOUT admin rights on purpose (least privilege). A short allow-list of jobs genuinely need them; each one is:
  1. a fixed PowerShell template with strictly validated arguments (no free-form commands ever run as admin),
  2. approved by you inside Pakman first (the tools are risk 3: the Guardian always asks),
  3. then started with ShellExecuteEx verb "runas", so Windows shows its real UAC prompt (you can still say No there),
  4. waited for with a timeout; its result comes back through a JSON file and is checked,
  5. written to the audit log (action, arguments, outcome).
If you press No on the Windows prompt, nothing runs and Pakman says so."""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import time

SERVICE = re.compile(r"^[A-Za-z0-9_.\- ]{1,80}$")
ADAPTER = re.compile(r"^[A-Za-z0-9_.()\- ]{1,64}$")
DOMAIN = re.compile(r"^(?=.{3,253}$)(?!-)[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+$")


def _q(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


# action -> (what you'll be asked, needs: {arg: regex}, PowerShell body that sets $r)
ACTIONS: dict[str, tuple[str, dict, str]] = {
    "check": ("Check that administrator actions work (changes nothing)", {},
              "$r = @{admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("
              "[Security.Principal.WindowsBuiltInRole]::Administrator)}"),
    "service_restart": ("Restart the Windows service '{name}'", {"name": SERVICE},
                        "Restart-Service -Name %name% -Force -ErrorAction Stop; $r = @{status = (Get-Service -Name %name%).Status.ToString()}"),
    "service_stop": ("Stop the Windows service '{name}'", {"name": SERVICE},
                     "Stop-Service -Name %name% -Force -ErrorAction Stop; $r = @{status = (Get-Service -Name %name%).Status.ToString()}"),
    "service_start": ("Start the Windows service '{name}'", {"name": SERVICE},
                      "Start-Service -Name %name% -ErrorAction Stop; $r = @{status = (Get-Service -Name %name%).Status.ToString()}"),
    "adapter_disable": ("Turn off the network adapter '{name}'", {"name": ADAPTER},
                        "Disable-NetAdapter -Name %name% -Confirm:$false -ErrorAction Stop; $r = @{status = (Get-NetAdapter -Name %name%).Status.ToString()}"),
    "adapter_enable": ("Turn on the network adapter '{name}'", {"name": ADAPTER},
                       "Enable-NetAdapter -Name %name% -Confirm:$false -ErrorAction Stop; $r = @{status = (Get-NetAdapter -Name %name%).Status.ToString()}"),
    "repair_system_files": ("Check and repair Windows system files (sfc /scannow, takes several minutes)", {},
                            "$o = (& sfc.exe /scannow) -join ' '; $r = @{exit = $LASTEXITCODE; summary = ($o -replace '\\s+', ' ').Substring(0, [Math]::Min(600, ($o -replace '\\s+', ' ').Length))}"),
    "block_site": ("Block the website '{domain}' on this PC (hosts file)", {"domain": DOMAIN},
                   "$h = \"$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; $line = \"0.0.0.0 \" + %domain% + \" # added by Pakman\"; "
                   "if (-not (Select-String -Path $h -SimpleMatch -Pattern $line -Quiet)) { Add-Content -Path $h -Value $line -Encoding ascii }; "
                   "$r = @{blocked = [bool](Select-String -Path $h -SimpleMatch -Pattern $line -Quiet)}"),
    "unblock_site": ("Unblock the website '{domain}' (hosts file)", {"domain": DOMAIN},
                     "$h = \"$env:SystemRoot\\System32\\drivers\\etc\\hosts\"; $line = \"0.0.0.0 \" + %domain% + \" # added by Pakman\"; "
                     "(Get-Content -Path $h) | Where-Object { $_ -ne $line } | Set-Content -Path $h -Encoding ascii; "
                     "$r = @{blocked = [bool](Select-String -Path $h -SimpleMatch -Pattern $line -Quiet)}"),
}
TIMEOUTS = {"repair_system_files": 1800}


def describe(action: str, args: dict) -> str:
    if action not in ACTIONS:
        raise ValueError(f"not an administrator action Pakman offers: {action}")
    return ACTIONS[action][0].format(**{k: str(v) for k, v in args.items()})


def build_script(action: str, args: dict, result_file: str) -> str:
    """The exact PowerShell that will run as admin. Every argument is validated and single-quoted; nothing else is accepted."""
    if action not in ACTIONS:
        raise ValueError(f"not an administrator action Pakman offers: {action}")
    _label, needs, body = ACTIONS[action]
    extra = set(args) - set(needs)
    if extra:
        raise ValueError(f"unexpected argument(s): {', '.join(sorted(extra))}")
    quoted = {}
    for k, rx in needs.items():
        v = str(args.get(k, "")).strip()
        if not rx.match(v):
            raise ValueError(f"'{v}' isn't a valid {k}")
        quoted[k] = _q(v)
    for k, v in quoted.items():
        body = body.replace(f"%{k}%", v)
    return ("$ErrorActionPreference = 'Stop'; $r = @{}; "
            f"try {{ {body}; $r.ok = $true }} catch {{ $r = @{{ok = $false; error = $_.Exception.Message}} }}; "
            f"$r | ConvertTo-Json -Compress | Set-Content -Path {_q(result_file)} -Encoding utf8")


def _shell_execute_runas(exe: str, params: str, timeout: float) -> tuple[str, int | None]:
    """Start `exe params` elevated (Windows shows its UAC prompt) and wait. ('ok'|'declined'|'timeout'|'failed', exit code)."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]
    SEE_MASK_NOCLOSEPROCESS, SW_HIDE, ERROR_CANCELLED = 0x40, 0, 1223
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS, lpVerb="runas",
                             lpFile=exe, lpParameters=params, nShow=SW_HIDE)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        return ("declined" if err == ERROR_CANCELLED else "failed"), err
    k32 = ctypes.windll.kernel32
    try:
        if k32.WaitForSingleObject(info.hProcess, int(timeout * 1000)) != 0:
            return "timeout", None
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return "ok", int(code.value)
    finally:
        k32.CloseHandle(info.hProcess)


class ElevationBroker:
    def __init__(self, audit=None, runner=None):
        self.audit = audit
        self.runner = runner or _shell_execute_runas          # tests pass a fake (labelled mock)

    def run(self, action: str, args: dict | None = None) -> dict:
        args = dict(args or {})
        if os.name != "nt" and self.runner is _shell_execute_runas:
            return {"ok": False, "error": "administrator actions are for the Windows app"}
        what = describe(action, args)
        result_file = os.path.join(tempfile.gettempdir(), f"pakman-admin-{os.getpid()}-{int(time.time() * 1000)}.json")
        script = build_script(action, args, result_file)
        enc = base64.b64encode(script.encode("utf-16-le")).decode()
        params = f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {enc}"
        t0 = time.time()
        state, code = self.runner("powershell.exe", params, TIMEOUTS.get(action, 120))
        res: dict = {"ok": False, "action": action, "what": what, "secs": round(time.time() - t0, 1)}
        if state == "declined":
            res["error"] = "you said No on the Windows prompt, so nothing was changed"
        elif state == "timeout":
            res["error"] = "it didn't finish in time"
        elif state != "ok":
            res["error"] = f"Windows couldn't start it (error {code})"
        else:
            try:
                with open(result_file, encoding="utf-8-sig") as f:
                    out = json.load(f)
                res.update({k: v for k, v in out.items() if k != "ok"})
                res["ok"] = bool(out.get("ok"))
            except (OSError, ValueError):
                res["error"] = "it ran but didn't report a result"
        try:
            os.remove(result_file)
        except OSError:
            pass
        if self.audit is not None:
            self.audit.log("admin_action", action=action, args=args, ok=res["ok"], outcome=state, error=str(res.get("error", ""))[:200])
        return res

    def say(self, res: dict) -> str:
        if not res.get("ok"):
            return f"Didn't do it: {res.get('error') or 'it failed'}."
        a = res.get("action")
        if a == "check":
            return "Administrator actions work: Windows asked you and the action ran with admin rights." if res.get("admin") else \
                "It ran, but without administrator rights."
        if a and a.startswith("service_"):
            return f"Done - the service is now {res.get('status', 'updated')}."
        if a and a.startswith("adapter_"):
            return f"Done - the adapter is now {res.get('status', 'updated')}."
        if a == "repair_system_files":
            return "System file check finished: " + str(res.get("summary", ""))[:300]
        if a in ("block_site", "unblock_site"):
            return "Done - it's blocked now." if res.get("blocked") else "Done - it isn't blocked any more."
        return "Done."

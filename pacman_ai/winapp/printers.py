"""Printers and print queues: list printers (which is default, online/offline), list jobs, pause/resume/cancel ONE job, choose the
default printer. Scanners: list WIA scanners and scan one page when a WIA scanner is present.

Windows interfaces: Win32_Printer (CIM) for printers and SetDefaultPrinter, the PrintManagement cmdlets (Get/Suspend/Resume/
Remove-PrintJob) for jobs, and the WIA Automation Layer (WIA.DeviceManager, part of Windows) for scanners. Every change is read
back with a separate query afterwards. Printer names and job ids are passed as data (winps), never pasted into a script.

Jobs from OTHER users on a shared printer need the 'Manage documents' right; Windows refuses otherwise and Pakman says so."""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import winps
from ..paths import expand as _expand

STATUS = {1: "other", 2: "unknown", 3: "idle", 4: "printing", 5: "warming up", 6: "stopped", 7: "offline"}

LIST = r"""
$jobs = @{}
try { Get-Printer -ErrorAction Stop | ForEach-Object { $jobs[$_.Name] = [int]$_.JobCount } } catch {}
$rows = @(Get-CimInstance Win32_Printer -ErrorAction Stop | ForEach-Object {
  [pscustomobject]@{ name = [string]$_.Name; default = [bool]$_.Default; offline = [bool]$_.WorkOffline; status = [int]$_.PrinterStatus;
                     driver = [string]$_.DriverName; port = [string]$_.PortName; shared = [bool]$_.Shared; network = [bool]$_.Network;
                     jobs = $(if ($jobs.ContainsKey([string]$_.Name)) { $jobs[[string]$_.Name] } else { $null }) }
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""

JOBS = r"""
$rows = @(Get-PrintJob -PrinterName $A.printer -ErrorAction Stop | ForEach-Object {
  [pscustomobject]@{ id = [int]$_.Id; document = [string]$_.DocumentName; user = [string]$_.UserName; status = [string]$_.JobStatus;
                     pages = [int]$_.TotalPages; printed = [int]$_.PagesPrinted; size = [int64]$_.Size;
                     submitted = $(if ($_.SubmittedTime) { $_.SubmittedTime.ToString('yyyy-MM-dd HH:mm') } else { '' }) }
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""

JOB_ACTION = r"""
$id = [int]$A.id
switch ([string]$A.action) {
  'pause'  { Suspend-PrintJob -PrinterName $A.printer -ID $id -ErrorAction Stop | Out-Null }
  'resume' { Resume-PrintJob -PrinterName $A.printer -ID $id -ErrorAction Stop | Out-Null }
  'cancel' { Remove-PrintJob -PrinterName $A.printer -ID $id -ErrorAction Stop | Out-Null }
  default  { throw 'unknown job action' }
}
@{ done = $true } | ConvertTo-Json -Compress
"""

SET_DEFAULT = r"""
$p = Get-CimInstance Win32_Printer -ErrorAction Stop | Where-Object { $_.Name -eq [string]$A.name } | Select-Object -First 1
if (-not $p) { throw 'printer not found' }
$r = Invoke-CimMethod -InputObject $p -MethodName SetDefaultPrinter -ErrorAction Stop
@{ code = [int]$r.ReturnValue } | ConvertTo-Json -Compress
"""

SCANNERS = r"""
$dm = New-Object -ComObject WIA.DeviceManager
$rows = @(foreach ($i in $dm.DeviceInfos) {
  $name = ''; $maker = ''
  try { $name = [string]$i.Properties.Item('Name').Value } catch {}
  try { $maker = [string]$i.Properties.Item('Manufacturer').Value } catch {}
  [pscustomobject]@{ id = [string]$i.DeviceID; type = [int]$i.Type; name = $name; maker = $maker }
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""

SCAN = r"""
$dm = New-Object -ComObject WIA.DeviceManager
$info = $null
foreach ($i in $dm.DeviceInfos) { if ([string]$i.DeviceID -eq [string]$A.id) { $info = $i } }
if (-not $info) { throw 'that scanner is no longer connected' }
$dev = $info.Connect()
$item = $dev.Items.Item(1)
$img = $item.Transfer('{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}')
$path = [string]$A.base + '.' + [string]$img.FileExtension
if (Test-Path -LiteralPath $path) { throw 'output file already exists' }
$img.SaveFile($path)
@{ path = $path; width = [int]$img.Width; height = [int]$img.Height } | ConvertTo-Json -Compress
"""

LEGACY_KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Windows"


class Printers:
    """`run` is winps.run_json; unit tests pass a labelled fake that plays the part of Windows."""

    def __init__(self, run=None, audit=None, reg=None):
        self.run = run or winps.run_json
        self.audit = audit
        self.reg = reg

    def _log(self, event, **kw):
        if self.audit is not None:
            try:
                self.audit.log(event, **kw)
            except Exception:  # noqa: BLE001
                pass

    # ---- printers
    def printers(self) -> list[dict]:
        return winps.as_list(self.run(LIST, {}, timeout=30))

    def resolve(self, name: str, printers: list[dict] | None = None) -> dict:
        ps = printers if printers is not None else self.printers()
        n = str(name or "").strip().lower()
        if not ps:
            raise RuntimeError("Windows lists no printers")
        if not n or n == "default":
            d = next((p for p in ps if p["default"]), None)
            if d:
                return d
            raise RuntimeError("there's no default printer; say which one")
        for test in (lambda p: p["name"].lower() == n, lambda p: n in p["name"].lower()):
            hits = [p for p in ps if test(p)]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise RuntimeError(f"more than one printer matches '{name}': " + "; ".join(p["name"] for p in hits))
        raise RuntimeError(f"no printer matches '{name}'. Printers: " + "; ".join(p["name"] for p in ps))

    def report(self) -> str:
        ps = self.printers()
        if not ps:
            return "Windows lists no printers."
        lines = []
        for p in sorted(ps, key=lambda p: (not p["default"], p["name"].lower())):
            st = "offline" if p.get("offline") else STATUS.get(p.get("status"), "unknown")
            jobs = f", {p['jobs']} job(s) waiting" if p.get("jobs") else ""
            lines.append(f"  {p['name']}{' (DEFAULT)' if p['default'] else ''} - {st}{jobs}{', network' if p.get('network') else ''}")
        note = "\nWindows is set to manage the default printer itself, so it may change it back later." if self.windows_manages_default() else ""
        return "Printers:\n" + "\n".join(lines) + note

    def windows_manages_default(self) -> bool:
        """Settings > Printers & scanners > 'Let Windows manage my default printer' (LegacyDefaultPrinterMode = 0)."""
        reg = self.reg
        if reg is None:
            if os.name != "nt":
                return False
            import winreg as reg
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, LEGACY_KEY) as k:
                return int(reg.QueryValueEx(k, "LegacyDefaultPrinterMode")[0]) == 0
        except OSError:
            return False

    def set_default(self, name: str) -> str:
        p = self.resolve(name)
        if p["default"]:
            return f"'{p['name']}' is already the default printer."
        res = self.run(SET_DEFAULT, {"name": p["name"]}, timeout=30) or {}
        now = next((x["name"] for x in self.printers() if x["default"]), "")
        ok = now == p["name"]
        self._log("printer_default", printer=p["name"], ok=ok, code=res.get("code"))
        if not ok:
            return f"Windows didn't make '{p['name']}' the default (code {res.get('code')}); the default is still '{now or 'none'}'."
        note = (" Note: 'Let Windows manage my default printer' is on, so Windows may switch it back; turn that off in "
                "Settings > Bluetooth & devices > Printers & scanners to keep your choice.") if self.windows_manages_default() else ""
        return f"'{p['name']}' is now the default printer (read back from Windows).{note}"

    # ---- jobs
    def jobs(self, printer: str = "") -> tuple[dict, list[dict]]:
        p = self.resolve(printer)
        return p, winps.as_list(self.run(JOBS, {"printer": p["name"]}, timeout=30))

    def jobs_report(self, printer: str = "") -> str:
        if not str(printer or "").strip():
            out = []
            for p in self.printers():
                js = winps.as_list(self.run(JOBS, {"printer": p["name"]}, timeout=30))
                out += [f"  [{p['name']}] job {j['id']}: {j['document']} ({j['user']}) - {j['status'] or 'waiting'}, {j['pages']} page(s)" for j in js]
            return ("Print jobs:\n" + "\n".join(out)) if out else "No print jobs are waiting on any printer."
        p, js = self.jobs(printer)
        if not js:
            return f"No print jobs on '{p['name']}'."
        return f"Print jobs on '{p['name']}':\n" + "\n".join(
            f"  job {j['id']}: {j['document']} ({j['user']}, sent {j['submitted']}) - {j['status'] or 'waiting'}, {j['printed']}/{j['pages']} page(s)" for j in js)

    def job(self, action: str, printer: str, job_id) -> str:
        a = str(action or "").strip().lower()
        a = {"suspend": "pause", "hold": "pause", "continue": "resume", "release": "resume", "delete": "cancel", "remove": "cancel"}.get(a, a)
        if a not in ("pause", "resume", "cancel"):
            raise ValueError("action is pause, resume or cancel")
        try:
            jid = int(str(job_id).strip().lstrip("#"))
        except ValueError:
            raise ValueError("job is the job number from 'list print jobs'") from None
        p, js = self.jobs(printer)
        j = next((x for x in js if int(x["id"]) == jid), None)
        if j is None:
            return f"There's no job {jid} on '{p['name']}' (it may have finished already)."
        self.run(JOB_ACTION, {"printer": p["name"], "id": jid, "action": a}, timeout=30)
        time.sleep(0.3)                                                   # the spooler updates the job a moment later
        _p, after = self.jobs(p["name"])
        now = next((x for x in after if int(x["id"]) == jid), None)
        st = str((now or {}).get("status") or "").lower()
        if a == "cancel":
            ok = now is None or "delet" in st
        elif a == "pause":
            ok = now is not None and "paused" in st
        else:
            ok = now is None or "paused" not in st                        # a resumed job may already have printed and left the queue
        self._log("print_job", action=a, printer=p["name"], job=jid, document=j["document"][:80], ok=ok)
        what = f"job {jid} ('{j['document']}') on '{p['name']}'"
        if not ok:
            return f"Windows accepted the request but {what} now reads '{(now or {}).get('status') or 'gone'}', so I can't confirm it was {a}d."
        return {"pause": f"Paused {what} (it now reads: {now['status'] if now else 'paused'}).",
                "resume": f"Resumed {what}." + (" It has left the queue." if now is None else f" It now reads: {now['status'] or 'waiting'}."),
                "cancel": f"Cancelled {what}; it's no longer in the queue." if now is None else f"Cancelling {what}; Windows shows it as deleting."}[a]

    # ---- scanners
    def scanners(self) -> list[dict]:
        return [s for s in winps.as_list(self.run(SCANNERS, {}, timeout=30)) if int(s.get("type", 0)) == 1]

    def scanners_report(self) -> str:
        try:
            ss = self.scanners()
        except RuntimeError as e:
            return f"Windows Image Acquisition (WIA) isn't answering: {e}. Scanning isn't available on this PC right now."
        if not ss:
            return "No scanners are connected through Windows Image Acquisition (WIA), so Pakman can't scan on this PC."
        return "Scanners (WIA):\n" + "\n".join(f"  {s['name']}{' by ' + s['maker'] if s.get('maker') else ''}" for s in ss)

    def scan(self, scanner: str = "", folder: str = "") -> str:
        try:
            ss = self.scanners()
        except RuntimeError as e:
            return f"Scanning isn't available: Windows Image Acquisition (WIA) didn't answer ({e})."
        if not ss:
            return "There's no WIA scanner connected, so I can't scan. (Scanners that only work with their maker's app aren't supported.)"
        n = str(scanner or "").strip().lower()
        hits = [s for s in ss if not n or n in s["name"].lower()]
        if not hits:
            raise RuntimeError(f"no scanner matches '{scanner}'. Scanners: " + "; ".join(s["name"] for s in ss))
        if len(hits) > 1:
            from ..core.actions import needs_choice
            raise needs_choice(RuntimeError, "Which scanner?", "scanner", [s["name"] for s in hits])
        out_dir = Path(_expand(folder or "~/Pictures/Scans"))   # Pictures as Windows has it (it may be in OneDrive)
        out_dir.mkdir(parents=True, exist_ok=True)
        base = str(out_dir / time.strftime("Scan %Y-%m-%d %H%M%S"))
        res = self.run(SCAN, {"id": hits[0]["id"], "base": base}, timeout=180) or {}
        path = Path(str(res.get("path") or ""))
        ok = path.is_file() and path.stat().st_size > 0
        self._log("scan", scanner=hits[0]["name"], ok=ok, path=str(path))
        if not ok:
            return "The scanner ran but no image file was saved."
        return f"Scanned one page from {hits[0]['name']}: {path} ({res.get('width')}x{res.get('height')}, {path.stat().st_size // 1024} KB, checked on disk)."

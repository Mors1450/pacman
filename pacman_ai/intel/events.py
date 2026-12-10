"""Event engine: things that HAPPEN on this PC or in your connected services, as named events anyone in Pakman can subscribe to.

Subscription API (for routines, agents, the UI):

    sub = app.events.subscribe("download.finished", fn)        # fnmatch patterns work: "device.*", "github.ci_*", "*"
    app.events.unsubscribe(sub)
    app.events.emit("my.event", {"x": 1}, key="dedup-key")       # sources call this; so can anything else
    app.events.recent(20, "file.*")  /  app.events.status()  /  app.events.catalog()

Every event is a dict {name, ts, source, key, data, severity}. `data` comes from the outside world (file names, device names, CI job
names) and is UNTRUSTED: never treat it as instructions. Delivery to subscribers happens on one worker thread, so a slow subscriber
never blocks a watcher, and a failing subscriber never breaks the others. Events with a `key` are deduplicated (in memory for
`dedup_window` seconds, and across restarts in SQLite for `persist=True` events such as a CI failure), so a restart or a duplicate
notification never repeats a side effect.

Sources start ON DEMAND: a watcher runs only while some subscription matches its event names (or you switched it on in
events.sources.<name>), so nothing watches your PC unless something needs it. Each source reports its state (running / idle /
unsupported / error + detail) in status(). All watchers are Windows-native:

  folder          file.created/modified/deleted/renamed  ReadDirectoryChangesW (kernel notifications, no polling)
  downloads       download.finished                      the same, on your Downloads folder: a .crdownload/.partial/.part file
                                                         turns into the finished file
  process         process.started / process.stopped      Toolhelp32 snapshot diff every few seconds (ctypes; no PowerShell)
  device          device.connected / device.disconnected a long-lived PowerShell helper using Register-CimIndicationEvent on
                                                         Win32_PnPEntity (WMI pushes the events; restarts with backoff if it dies)
  power           power.changed / battery.low            GetSystemPowerStatus every 30 s (a few microseconds of CPU)
  network         network.changed                        NotifyAddrChange (kernel notification when addresses change)
  github          github.ci_failed / github.ci_passed    Actions runs of watched repos, ETag polling (a 304 is free) with backoff
  notifications   notification.arrived                   Windows' own notification database (winapp/notifications.py), re-read only
                                                         when its file changes; needs your consent (notifications.read)
  calendar        calendar.soon                          emitted by the existing calendar alert job (no extra polling)
  schedule        schedule.fired                         the existing durable scheduler (kind 'event')
"""
from __future__ import annotations

import ctypes
import fnmatch
import itertools
import json
import os
import queue
import subprocess
import threading
import time
from collections import deque

from ..util import short

CATALOG = {
    "file.created": "a file appeared in a watched folder", "file.modified": "a file in a watched folder changed",
    "file.deleted": "a file in a watched folder was deleted", "file.renamed": "a file in a watched folder was renamed",
    "download.finished": "a browser download finished (the .crdownload/.part file became the real file)",
    "process.started": "a program started", "process.stopped": "a program exited",
    "device.connected": "a device was plugged in / connected", "device.disconnected": "a device was unplugged / disconnected",
    "power.changed": "the PC switched between battery and mains power", "battery.low": "the battery dropped below the threshold",
    "network.changed": "the network connection changed (connected/disconnected)",
    "github.ci_failed": "a GitHub Actions run failed in a watched repo", "github.ci_passed": "a GitHub Actions run passed in a watched repo",
    "calendar.soon": "a calendar event starts soon", "schedule.fired": "a scheduled time arrived",
    "notification.arrived": "a Windows notification arrived (Discord, WhatsApp, Teams, Outlook...; needs notifications.read)",
}
PARTIAL_SUFFIXES = (".crdownload", ".partial", ".part", ".download", ".opdownload", ".tmp")


class Source:
    """A watcher. Subclasses implement run(stop) (blocking, returns when stop is set) and say which events they produce."""
    name = ""
    events: tuple[str, ...] = ()
    windows_only = True

    def __init__(self, engine: "EventEngine"):
        self.engine = engine
        self.state, self.detail = "idle", ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def supported(self) -> bool:
        return os.name == "nt" or not self.windows_only

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        if self.running():
            return True
        if not self.supported():
            self.state, self.detail = "unsupported", "needs Windows"
            return False
        self._stop.clear()
        self.state, self.detail = "running", ""
        self._thread = threading.Thread(target=self._guard, name=f"events-{self.name}", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        self.on_stop()
        if self.state == "running":
            self.state = "idle"

    def on_stop(self) -> None:
        pass

    def _guard(self) -> None:
        backoff = 2.0
        while not self._stop.is_set():
            try:
                self.run(self._stop)
                if self._stop.is_set():
                    break
                backoff = 2.0
            except Exception as e:  # noqa: BLE001 - a watcher must never take Pakman down; it retries with backoff
                self.state, self.detail = "error", f"{type(e).__name__}: {short(str(e), 160)} (retrying)"
                self.engine.log_source(self.name, self.detail)
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 2, 300)
                self.state = "running"
        if self.state == "running":
            self.state = "idle"

    def run(self, stop: threading.Event) -> None:
        raise NotImplementedError


# ====================================================================== folders (ReadDirectoryChangesW)

FILE_LIST_DIRECTORY = 0x0001
SHARE_ALL = 0x7
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
NOTIFY_FILTER = 0x1 | 0x2 | 0x8 | 0x10                 # FILE_NAME, DIR_NAME, SIZE, LAST_WRITE
ACTIONS = {1: "created", 2: "deleted", 3: "modified", 4: "renamed_from", 5: "renamed_to"}
ERROR_OPERATION_ABORTED = 995


def parse_notify(buf: bytes) -> list[tuple[str, str]]:
    """FILE_NOTIFY_INFORMATION records -> [(action, relative name)]. Pure, so it is unit-tested everywhere."""
    out, off = [], 0
    while off + 12 <= len(buf):
        nxt, action, nlen = int.from_bytes(buf[off:off + 4], "little"), int.from_bytes(buf[off + 4:off + 8], "little"), \
            int.from_bytes(buf[off + 8:off + 12], "little")
        name = buf[off + 12:off + 12 + nlen].decode("utf-16-le", "replace")
        out.append((ACTIONS.get(action, "unknown"), name))
        if nxt == 0:
            break
        off += nxt
    return out


def pack_notify(items: list[tuple[int, str]]) -> bytes:
    """Build a FILE_NOTIFY_INFORMATION buffer (tests only)."""
    recs = []
    for i, (action, name) in enumerate(items):
        n = name.encode("utf-16-le")
        size = (12 + len(n) + 3) & ~3
        recs.append((action, n, size))
    out = b""
    for i, (action, n, size) in enumerate(recs):
        nxt = 0 if i == len(recs) - 1 else size
        rec = nxt.to_bytes(4, "little") + action.to_bytes(4, "little") + len(n).to_bytes(4, "little") + n
        out += rec + b"\0" * (size - len(rec))
    return out


class DownloadTracker:
    """Turns raw folder changes into 'download finished'. Browsers write X.crdownload / X.part, then rename it to X (or write X and
    delete the partial). A finished download = a partial file renamed to a non-partial name, or a partial deleted while X exists."""

    def __init__(self, folder: str, exists=os.path.exists, size=os.path.getsize):
        self.folder, self.exists, self.size = folder, exists, size
        self._from: str | None = None

    @staticmethod
    def partial(name: str) -> bool:
        low = name.lower()
        return low.endswith(PARTIAL_SUFFIXES) or low.startswith("unconfirmed ")

    def feed(self, action: str, name: str) -> list[dict]:
        out = []
        if action == "renamed_from":
            self._from = name
            return out
        if action == "renamed_to":
            old, self._from = self._from, None
            if old and self.partial(old) and not self.partial(name):
                out.append(self._done(name))
        elif action == "deleted" and self.partial(name):
            base = name
            for suf in PARTIAL_SUFFIXES:
                if base.lower().endswith(suf):
                    base = base[: -len(suf)]
                    break
            if base and base != name and self.exists(os.path.join(self.folder, base)):
                out.append(self._done(base))
        return out

    def _done(self, name: str) -> dict:
        p = os.path.join(self.folder, name)
        try:
            sz = self.size(p)
        except OSError:
            sz = None
        return {"path": p, "name": name, "ext": os.path.splitext(name)[1].lower(), "size": sz}


class _DirWatch:
    """One folder, watched with ReadDirectoryChangesW (synchronous call on a worker thread; CancelIoEx wakes it to stop)."""

    def __init__(self, path: str, recursive: bool):
        self.path, self.recursive = path, recursive
        self.handle = None

    def open(self):
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        h = k.CreateFileW(self.path, FILE_LIST_DIRECTORY, SHARE_ALL, None, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, None)
        if not h or h == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error() or k.GetLastError(), f"can't watch {self.path}")
        self.handle = h

    def read(self) -> list[tuple[str, str]]:
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p]
        k.ReadDirectoryChangesW.restype = wintypes.BOOL
        buf = ctypes.create_string_buffer(64 * 1024)
        got = wintypes.DWORD(0)
        ok = k.ReadDirectoryChangesW(self.handle, buf, len(buf), bool(self.recursive), NOTIFY_FILTER, ctypes.byref(got), None, None)
        if not ok:
            err = k.GetLastError()
            if err == ERROR_OPERATION_ABORTED:
                return []
            raise OSError(err, "ReadDirectoryChangesW failed")
        if got.value == 0:                            # buffer overflowed: too many changes at once; report it instead of guessing
            return [("overflow", "")]
        return parse_notify(buf.raw[:got.value])

    def cancel(self):
        if self.handle:
            try:
                k = ctypes.windll.kernel32
                k.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                k.CancelIoEx(self.handle, None)
            except Exception:  # noqa: BLE001
                pass

    def close(self):
        if self.handle:
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            except Exception:  # noqa: BLE001
                pass
            self.handle = None


class FolderSource(Source):
    name = "folder"
    events = ("file.created", "file.modified", "file.deleted", "file.renamed")

    def __init__(self, engine, path: str = "", recursive: bool = False, name: str = ""):
        super().__init__(engine)
        self.path, self.recursive = os.path.realpath(os.path.expanduser(path)) if path else "", recursive
        if name:
            self.name = name
        self.watch: _DirWatch | None = None
        self._last: dict[tuple[str, str], float] = {}

    def on_stop(self):
        if self.watch:
            self.watch.cancel()

    def run(self, stop):
        if not os.path.isdir(self.path):
            raise OSError(2, f"folder not found: {self.path}")
        self.watch = _DirWatch(self.path, self.recursive)
        self.watch.open()
        self.detail = f"watching {self.path}"
        try:
            while not stop.is_set():
                for action, rel in self.watch.read():
                    if stop.is_set():
                        break
                    self.handle(action, rel)
        finally:
            self.watch.close()

    def handle(self, action: str, rel: str) -> None:
        if action == "overflow":
            self.engine.emit("file.modified", {"folder": self.path, "path": self.path, "overflow": True}, source=self.name)
            return
        name = {"created": "file.created", "deleted": "file.deleted", "modified": "file.modified", "renamed_to": "file.renamed"}.get(action)
        if not name:
            return
        now = time.monotonic()
        k = (name, rel)
        if name == "file.modified" and now - self._last.get(k, 0) < 1.0:     # editors write the same file several times in a row
            return
        self._last[k] = now
        if len(self._last) > 2000:
            self._last.clear()
        p = os.path.join(self.path, rel)
        self.engine.emit(name, {"folder": self.path, "path": p, "name": os.path.basename(rel), "ext": os.path.splitext(rel)[1].lower()},
                         source=self.name)


def downloads_folder() -> str:
    """The user's real Downloads folder (it can be moved), via SHGetKnownFolderPath(FOLDERID_Downloads)."""
    if os.name == "nt":
        try:
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
            fid = GUID(0x374DE290, 0x123F, 0x4565, (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                p = out.value
                ctypes.windll.ole32.CoTaskMemFree(out)
                if p:
                    return p
        except Exception:  # noqa: BLE001
            pass
    return os.path.join(os.path.expanduser("~"), "Downloads")


class DownloadSource(FolderSource):
    name = "downloads"
    events = ("download.finished",)

    def __init__(self, engine, path: str = ""):
        super().__init__(engine, path or engine.cfg.get("events.downloads_folder", "") or downloads_folder(), False, "downloads")
        self.tracker = DownloadTracker(self.path)

    def handle(self, action: str, rel: str) -> None:
        for d in self.tracker.feed(action, rel):
            self.engine.emit("download.finished", d, key=f"dl:{d['path']}:{d['size']}", source=self.name)


# ====================================================================== processes (Toolhelp32)

class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32), ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260)]


def process_snapshot() -> dict[int, tuple[str, int]]:
    """{pid: (exe name, parent pid)} for every process, via CreateToolhelp32Snapshot."""
    k = ctypes.windll.kernel32
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PE32)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)                    # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        raise OSError("CreateToolhelp32Snapshot failed")
    out = {}
    try:
        e = _PE32()
        e.dwSize = ctypes.sizeof(_PE32)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[int(e.th32ProcessID)] = (e.szExeFile, int(e.th32ParentProcessID))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def diff_processes(before: dict, after: dict) -> tuple[list[dict], list[dict]]:
    started = [{"pid": p, "name": after[p][0], "parent_pid": after[p][1]} for p in after if p not in before or before[p][0] != after[p][0]]
    stopped = [{"pid": p, "name": before[p][0]} for p in before if p not in after or after[p][0] != before[p][0]]
    return started, stopped


class ProcessSource(Source):
    name = "process"
    events = ("process.started", "process.stopped")

    def __init__(self, engine, snapshot=None):
        super().__init__(engine)
        self.snapshot = snapshot or process_snapshot

    def run(self, stop):
        every = max(1.0, float(self.engine.cfg.get("events.process_poll", 3.0)))
        prev = self.snapshot()
        self.detail = f"{len(prev)} processes, checking every {every:g} s"
        while not stop.wait(every):
            cur = self.snapshot()
            started, stopped = diff_processes(prev, cur)
            for p in started:
                self.engine.emit("process.started", p, key=f"ps:{p['pid']}:{p['name']}", source=self.name)
            for p in stopped:
                self.engine.emit("process.stopped", p, key=f"pe:{p['pid']}:{p['name']}", source=self.name)
            prev = cur


# ====================================================================== devices (PowerShell CIM indication helper)

DEVICE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$add = "SELECT * FROM __InstanceCreationEvent WITHIN 2 WHERE TargetInstance ISA 'Win32_PnPEntity'"
$del = "SELECT * FROM __InstanceDeletionEvent WITHIN 2 WHERE TargetInstance ISA 'Win32_PnPEntity'"
Register-CimIndicationEvent -Query $add -SourceIdentifier pmAdd | Out-Null
Register-CimIndicationEvent -Query $del -SourceIdentifier pmDel | Out-Null
[Console]::Out.WriteLine('{"ready":true}'); [Console]::Out.Flush()
while ($true) {
  $e = Wait-Event -Timeout 30
  if ($e) {
    $t = $e.SourceEventArgs.NewEvent.TargetInstance
    $o = [ordered]@{ kind = $(if ($e.SourceIdentifier -eq 'pmAdd') { 'connected' } else { 'disconnected' });
                     name = [string]$t.Name; class = [string]$t.PNPClass; id = [string]$t.PNPDeviceID; status = [string]$t.Status }
    [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress)); [Console]::Out.Flush()
    Remove-Event -EventIdentifier $e.EventIdentifier
  } else { [Console]::Out.WriteLine('{"alive":true}'); [Console]::Out.Flush() }
}
"""


def device_event(line: str) -> dict | None:
    """One JSON line from the helper -> event data (the hardware id is hashed: enough to dedup, no serial numbers kept)."""
    import hashlib
    try:
        d = json.loads(line)
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("kind") not in ("connected", "disconnected"):
        return None
    hid = hashlib.sha256(str(d.get("id", "")).encode()).hexdigest()[:12]
    return {"kind": d["kind"], "name": short(str(d.get("name") or "unknown device"), 100), "class": short(str(d.get("class") or ""), 40),
            "device": hid, "status": short(str(d.get("status") or ""), 20)}


class DeviceSource(Source):
    name = "device"
    events = ("device.connected", "device.disconnected")

    def __init__(self, engine, popen=subprocess.Popen):
        super().__init__(engine)
        self.popen, self.proc = popen, None

    def on_stop(self):
        p = self.proc
        if p is not None and p.poll() is None:
            try:
                from ..compat import kill_tree
                kill_tree(p)
            except Exception:  # noqa: BLE001
                pass

    def run(self, stop):
        from ..compat import CREATE_NO_WINDOW
        self.proc = self.popen(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", DEVICE_SCRIPT],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                               errors="replace", creationflags=CREATE_NO_WINDOW)
        self.detail = f"WMI device events (helper pid {self.proc.pid})"
        try:
            for line in self.proc.stdout:
                if stop.is_set():
                    break
                ev = device_event(line.strip())
                if ev:
                    self.engine.emit(f"device.{ev['kind']}", ev, key=f"dev:{ev['kind']}:{ev['device']}", source=self.name)
        finally:
            self.on_stop()
        if not stop.is_set():
            raise RuntimeError(f"device helper exited (code {self.proc.poll()})")


# ====================================================================== power / battery

class _SPS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_uint32), ("BatteryFullLifeTime", ctypes.c_uint32)]


def power_status() -> dict:
    s = _SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        raise OSError("GetSystemPowerStatus failed")
    has_batt = not (s.BatteryFlag & 128) and s.BatteryFlag != 255
    return {"ac": {0: False, 1: True}.get(s.ACLineStatus), "percent": s.BatteryLifePercent if has_batt and s.BatteryLifePercent <= 100 else None,
            "battery": has_batt, "saver": bool(s.SystemStatusFlag & 1)}


def power_changes(prev: dict | None, cur: dict, low: int) -> list[tuple[str, dict, str]]:
    out = []
    if prev is None:
        return out
    if cur.get("ac") is not None and prev.get("ac") is not None and cur["ac"] != prev["ac"]:
        out.append(("power.changed", {"on_mains": cur["ac"], "percent": cur.get("percent")}, ""))
    p, q = prev.get("percent"), cur.get("percent")
    if p is not None and q is not None and q < low <= p and not cur.get("ac"):
        out.append(("battery.low", {"percent": q, "threshold": low}, f"batt:{time.strftime('%Y-%m-%d')}:{low}"))
    return out


class PowerSource(Source):
    name = "power"
    events = ("power.changed", "battery.low")

    def __init__(self, engine, reader=None):
        super().__init__(engine)
        self.reader = reader or power_status

    def run(self, stop):
        prev = None
        every = max(5.0, float(self.engine.cfg.get("events.power_poll", 30)))
        while True:
            cur = self.reader()
            self.detail = ("on mains" if cur.get("ac") else "on battery") + (f", {cur['percent']}%" if cur.get("percent") is not None else "")
            for name, data, key in power_changes(prev, cur, int(self.engine.cfg.get("events.battery_low", 20))):
                self.engine.emit(name, data, key=key or None, source=self.name, severity="high" if name == "battery.low" else "info")
            prev = cur
            if stop.wait(every):
                return


# ====================================================================== network (NotifyAddrChange)

def connected_state() -> bool:
    flags = ctypes.c_uint32(0)
    return bool(ctypes.windll.wininet.InternetGetConnectedState(ctypes.byref(flags), 0))


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", ctypes.c_uint32), ("OffsetHigh", ctypes.c_uint32),
                ("hEvent", ctypes.c_void_p)]


class NetworkSource(Source):
    name = "network"
    events = ("network.changed",)

    def run(self, stop):
        k, ip = ctypes.windll.kernel32, ctypes.windll.iphlpapi
        k.CreateEventW.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ip.NotifyAddrChange.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_OVERLAPPED)]
        ip.CancelIPChangeNotify.argtypes = [ctypes.POINTER(_OVERLAPPED)]
        ev = k.CreateEventW(None, False, False, None)
        state = connected_state()
        self.detail = "connected" if state else "offline"
        try:
            while not stop.is_set():
                ov = _OVERLAPPED()
                ov.hEvent = ev
                h = ctypes.c_void_p()
                r = ip.NotifyAddrChange(ctypes.byref(h), ctypes.byref(ov))
                if r not in (0, 997):                        # NO_ERROR / ERROR_IO_PENDING
                    raise OSError(r, "NotifyAddrChange failed")
                while not stop.is_set():
                    if k.WaitForSingleObject(ev, 1000) == 0:     # signalled: the address table changed
                        break
                else:
                    ip.CancelIPChangeNotify(ctypes.byref(ov))
                    return
                if stop.wait(2):                              # let DHCP settle, then read the result once
                    return
                now = connected_state()
                if now != state:
                    state = now
                    self.detail = "connected" if state else "offline"
                    self.engine.emit("network.changed", {"connected": state}, source=self.name)
        finally:
            k.CloseHandle(ctypes.c_void_p(ev))


# ====================================================================== Windows notifications

class NotificationSource(Source):
    name = "notifications"
    events = ("notification.arrived",)

    def __init__(self, engine, reader=None, stamp=None):
        super().__init__(engine)
        self.reader, self.stamp = reader, stamp

    def _stamp(self):
        from ..winapp import notifications as wn
        p = wn.db_path()
        out = []
        for f in (p, type(p)(str(p) + "-wal")):
            try:
                st = f.stat()
                out.append((st.st_mtime_ns, st.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def _read(self):
        from ..winapp import notifications as wn
        return wn.read(minutes=60, limit=20)

    def poll_once(self, seen: set, first: bool) -> None:
        items = (self.reader or self._read)()
        for n in reversed(items):
            k = f"{n.get('app')}|{n.get('title')}|{int(n.get('at') or 0)}"
            if k in seen:
                continue
            seen.add(k)
            if not first:
                self.engine.emit("notification.arrived", {"app": n.get("app", ""), "title": short(n.get("title", ""), 120),
                                                          "body": short(n.get("body", ""), 300), "at": n.get("at")},
                                 key="wpn:" + k, source=self.name)
        if len(seen) > 2000:
            seen.clear()

    def run(self, stop):
        seen: set = set()
        last, first = None, True
        every = max(5.0, float(self.engine.cfg.get("events.notifications_poll", 15)))
        while True:
            if not self.engine.cfg.get("notifications.read", False):
                self.state, self.detail = "running", "waiting for your OK to read notifications (notifications.allow)"
                first, last = True, None
            else:
                cur = (self.stamp or self._stamp)()
                if cur != last:                       # Windows changed the database: read it (a copy) once
                    self.poll_once(seen, first)
                    first, last = False, cur
                self.detail = f"reading Windows notifications when they change (checked every {every:g} s)"
            if stop.wait(every):
                return


# ====================================================================== GitHub CI

class GitHubCISource(Source):
    name = "github"
    events = ("github.ci_failed", "github.ci_passed")
    windows_only = False

    def __init__(self, engine, connectors=None):
        super().__init__(engine)
        self.connectors = connectors

    def repos(self) -> list[str]:
        return [str(r) for r in (self.engine.cfg.get("events.github_repos", []) or [])][:10]

    def poll_once(self) -> int:
        """One round over the watched repos. Returns the suggested wait. Runs that were already finished the first time we saw a repo
        are recorded silently, so starting the watcher never floods you with old failures."""
        gh = self.connectors.get("github")
        wait = 60
        for repo in self.repos():
            runs, not_modified, poll = gh.runs(repo, 10)
            wait = max(wait, poll)
            if not_modified:
                continue
            first = not self.engine.seen(f"gh-baseline:{repo}")
            for r in runs:
                if r.get("status") != "completed" or not r.get("conclusion"):
                    continue
                failed = r["conclusion"] in ("failure", "timed_out", "startup_failure")
                if r["conclusion"] not in ("success",) and not failed:
                    continue
                key = f"gh:{repo}:{r['id']}:{r.get('attempt', 1)}"
                if first:
                    self.engine.mark_seen(key)
                    continue
                self.engine.emit("github.ci_failed" if failed else "github.ci_passed",
                                 {k: r.get(k) for k in ("repo", "name", "branch", "sha", "conclusion", "url", "id")},
                                 key=key, persist=True, source=self.name, severity="high" if failed else "info")
            if first:
                self.engine.mark_seen(f"gh-baseline:{repo}")
        return wait

    def run(self, stop):
        from ..ext.connectors.base import ConnectorError
        backoff = 0
        while not stop.is_set():
            if not self.repos():
                self.detail = "no repositories watched (events.github_repos)"
                if stop.wait(60):
                    return
                continue
            try:
                wait = self.poll_once()
                backoff = 0
                self.state, self.detail = "running", f"watching {', '.join(self.repos())}"
            except ConnectorError as e:
                backoff = min(max(backoff * 2, 120), 1800)
                wait = backoff
                self.state, self.detail = "error", f"{e} (next try in {wait // 60 or 1} min)"
            if stop.wait(wait):
                return


# ====================================================================== the engine

class EventEngine:
    def __init__(self, cfg, db, bus=None, audit=None, estopped=None, connectors=None):
        self.cfg, self.db, self.bus, self.audit = cfg, db, bus, audit
        self.estopped = estopped or (lambda: False)
        db.script("""CREATE TABLE IF NOT EXISTS event_seen(key TEXT PRIMARY KEY, ts REAL);""")
        self._subs: dict[int, tuple[str, object, str]] = {}
        self._ids = itertools.count(1)
        self._lock = threading.RLock()
        self._q: queue.Queue = queue.Queue(maxsize=2000)
        self.ring: deque = deque(maxlen=300)
        self._recent_keys: dict[str, float] = {}
        self.dropped = 0
        self.sources: dict[str, Source] = {}
        self._worker: threading.Thread | None = None
        self._started = False
        self.connectors = connectors
        for s in (DownloadSource(self), ProcessSource(self), DeviceSource(self), PowerSource(self), NetworkSource(self),
                  NotificationSource(self), GitHubCISource(self, connectors)):
            self.sources[s.name] = s
        self._folders()
        if bus is not None:                       # emergency stop halts every watcher; resume brings back the ones still needed
            bus.subscribe(lambda ev: self.ensure_sources() if ev.get("kind") in ("estop", "resume") else None)

    def _folders(self) -> None:
        for i, f in enumerate(self.cfg.get("events.folders", []) or []):
            path = f.get("path") if isinstance(f, dict) else str(f)
            if path:
                label = os.path.basename(os.path.normpath(path)) or str(i)
                src = FolderSource(self, path, bool(f.get("recursive")) if isinstance(f, dict) else False, name=f"folder:{label}")
                if src.name in self.sources and getattr(self.sources[src.name], "path", "") != src.path:
                    src.name = f"folder:{label}:{i}"
                if src.name not in self.sources:
                    self.sources[src.name] = src

    def watch_folder(self, path: str, recursive: bool = False) -> str:
        p = os.path.realpath(os.path.expanduser(path))
        if not os.path.isdir(p):
            raise ValueError(f"no such folder: {path}")
        lst = [f for f in (self.cfg.get("events.folders", []) or []) if (f.get("path") if isinstance(f, dict) else f) != p]
        lst.append({"path": p, "recursive": bool(recursive)})
        self.cfg.set("events.folders", lst)
        self._folders()
        self.ensure_sources()
        return f"Watching {p}{' and its subfolders' if recursive else ''} for file changes (only while a rule or agent uses file.* events)."

    def unwatch_folder(self, path: str) -> str:
        p = os.path.realpath(os.path.expanduser(path))
        lst = [f for f in (self.cfg.get("events.folders", []) or []) if (f.get("path") if isinstance(f, dict) else f) != p]
        self.cfg.set("events.folders", lst)
        for n, s in list(self.sources.items()):
            if isinstance(s, FolderSource) and not isinstance(s, DownloadSource) and s.path == p:
                s.stop()
                del self.sources[n]
        return f"Stopped watching {p}."

    # ---- subscription API
    def subscribe(self, pattern: str, fn, name: str = "") -> int:
        if not pattern or not callable(fn):
            raise ValueError("subscribe(pattern, fn): a name pattern like 'device.*' and a function")
        with self._lock:
            sid = next(self._ids)
            self._subs[sid] = (pattern, fn, name or getattr(fn, "__name__", "subscriber"))
        self.ensure_sources()
        return sid

    def unsubscribe(self, sid: int) -> bool:
        with self._lock:
            gone = self._subs.pop(sid, None) is not None
        self.ensure_sources()
        return gone

    def subscriptions(self) -> list[dict]:
        with self._lock:
            return [{"id": i, "pattern": p, "name": n} for i, (p, _, n) in self._subs.items()]

    def wanted(self, src: Source) -> bool:
        if self.cfg.get(f"events.sources.{src.name}", None) is True:
            return True
        if self.cfg.get(f"events.sources.{src.name}", None) is False:
            return False
        with self._lock:
            pats = [p for p, _, _ in self._subs.values()]
        return any(fnmatch.fnmatchcase(e, p) for e in src.events for p in pats)

    def ensure_sources(self) -> None:
        if not self._started:
            return
        for s in list(self.sources.values()):
            want = self.wanted(s) and not self.estopped()
            if want and not s.running():
                s.start()
            elif not want and s.running():
                s.stop()

    def start(self) -> None:
        self._started = True
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._deliver_loop, name="events-deliver", daemon=True)
            self._worker.start()
        self.ensure_sources()

    def stop(self) -> None:
        self._started = False
        for s in self.sources.values():
            s.stop()
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass

    # ---- dedup
    def seen(self, key: str) -> bool:
        return bool(self.db.one("SELECT 1 AS x FROM event_seen WHERE key=?", (key,)))

    def mark_seen(self, key: str) -> None:
        self.db.run("INSERT OR IGNORE INTO event_seen(key, ts) VALUES(?,?)", (key, time.time()))

    # ---- emitting
    def emit(self, name: str, data: dict | None = None, key: str | None = None, source: str = "", severity: str = "info",
             persist: bool = False) -> dict | None:
        now = time.time()
        if key:
            window = float(self.cfg.get("events.dedup_window", 120))
            with self._lock:
                last = self._recent_keys.get(key)
                if last is not None and now - last < window:
                    return None
                self._recent_keys[key] = now
                if len(self._recent_keys) > 5000:
                    for k in [k for k, t in self._recent_keys.items() if now - t > window]:
                        self._recent_keys.pop(k, None)
            if persist:
                if self.seen(key):
                    return None
                self.mark_seen(key)
                self.db.run("DELETE FROM event_seen WHERE ts<?", (now - 90 * 86400,))
        ev = {"name": name, "ts": now, "source": source, "key": key or "", "severity": severity, "data": dict(data or {})}
        self.ring.append(ev)
        if self.bus is not None:
            self.bus.publish("event", name=name, source=source, severity=severity)
        if self._started:
            try:
                self._q.put_nowait(ev)
            except queue.Full:
                self.dropped += 1
        else:
            self._deliver(ev)
        return ev

    def _deliver_loop(self) -> None:
        while True:
            ev = self._q.get()
            if ev is None:
                if not self._started:
                    return
                continue
            self._deliver(ev)

    def _deliver(self, ev: dict) -> None:
        with self._lock:
            subs = [(sid, fn, n) for sid, (p, fn, n) in self._subs.items() if fnmatch.fnmatchcase(ev["name"], p)]
        for sid, fn, n in subs:
            try:
                fn(ev)
            except Exception as e:  # noqa: BLE001 - one broken subscriber never breaks the others
                self.log_source(f"subscriber {n}", f"{type(e).__name__}: {short(str(e), 120)}")

    def log_source(self, name: str, detail: str) -> None:
        if self.audit is not None:
            try:
                self.audit.log("event_source_error", source=name, error=detail[:200])
            except Exception:  # noqa: BLE001
                pass

    # ---- views
    def recent(self, n: int = 30, pattern: str = "*") -> list[dict]:
        return [e for e in list(self.ring) if fnmatch.fnmatchcase(e["name"], pattern or "*")][-n:]

    def status(self) -> list[dict]:
        out = []
        for s in self.sources.values():
            state = s.state if s.running() or s.state in ("unsupported", "error") else ("unsupported" if not s.supported() else "idle")
            out.append({"source": s.name, "events": list(s.events), "state": state, "detail": s.detail, "wanted": self.wanted(s)})
        return out

    @staticmethod
    def catalog() -> dict:
        return dict(CATALOG)

"""Device-control tools (displays, window layouts, audio endpoints, Bluetooth, printers/scanners, cameras, storage).

Registered from tools.register_all. Every changing tool names the exact device in its approval text (the risk function resolves
it from live Windows state when it can). Read-only tools are risk 0. The adapters live in pacman_ai/winapp/*."""
from __future__ import annotations

from .util import short


def _n(v, default, cast=float):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return default


def _display_identity(display: str) -> str:
    try:
        from .winapp import displays as D
        d = D.resolve(D.service().list(False), display)
        return f"display {d['number']} {d['name']} [{d['device']}] (now {d['width']}x{d['height']} @ {d['hz']} Hz, {d['orientation']})"
    except Exception:  # noqa: BLE001 - identity is best effort here; the tool itself re-resolves and fails clearly
        return f"display '{display or 'primary'}'"


def _audio_identity(kind: str, name: str) -> str:
    try:
        from .winapp import audiodev
        ad = audiodev.AudioDevices()
        e = audiodev.pick(ad.api.endpoints(audiodev.kind_flow(kind)), name)
        return f"'{e['name']}'"
    except Exception:  # noqa: BLE001
        return f"'{name}'"


def _job_identity(printer: str, job) -> str:
    try:
        from .winapp.printers import Printers
        p, js = Printers().jobs(printer)
        j = next(x for x in js if int(x["id"]) == int(str(job).lstrip("#")))
        return f"job {j['id']} '{short(j['document'], 60)}' by {j['user']} on '{p['name']}'"
    except Exception:  # noqa: BLE001
        return f"job {job} on '{printer or 'the default printer'}'"


def register(app, T, read_risk, write_risk) -> None:
    from .winapp import displays as D

    audit = getattr(app, "audit", None)

    def disp():
        return D.service(audit)

    def ws():
        if getattr(app, "_workspaces", None) is None:
            from .winapp.workspaces import Workspaces
            app._workspaces = Workspaces(app.db)
        return app._workspaces

    def audio():
        from .winapp.audiodev import AudioDevices
        return AudioDevices(audit=audit)

    def printers():
        from .winapp.printers import Printers
        return Printers(audit=audit)

    def storage():
        from .winapp.storage_win import Storage
        return Storage(audit=audit)

    # ---- displays
    T("display.list", "List the monitors/displays: which is primary, resolution, refresh rate, scaling, orientation, position", {},
      lambda: disp().report(), 0)
    T("display.modes", "List the resolutions and refresh rates a display supports", {"display?": "1, 2, primary, secondary or a monitor name"},
      lambda display="": disp().modes_text(display), 0)
    T("display.set", "Change a display's resolution, refresh rate or orientation. Windows tests the mode first; it goes back automatically "
      "unless the user says 'keep the display settings'",
      {"display?": "1, 2, primary, secondary or a monitor name", "width?": "e.g. 1920", "height?": "e.g. 1080", "hz?": "refresh rate, e.g. 144",
       "orientation?": "landscape | portrait | landscape flipped | portrait flipped"},
      lambda display="", width=None, height=None, hz=None, orientation=None: disp().change(display, width, height, hz, orientation),
      lambda a: (3, f"change {_display_identity(a.get('display', ''))} to "
                    + ", ".join(f"{k}={a[k]}" for k in ("width", "height", "hz", "orientation") if a.get(k) not in (None, ""))
                    + " (reverts in 20 s unless you keep it)"))
    T("display.keep", "Keep the display change that was just made (otherwise it reverts by itself)", {}, lambda: disp().confirm(), 1)
    T("display.undo", "Undo the display change that was just made", {}, lambda: disp().undo(), 1)
    T("display.primary", "Make a display the main (primary) display; reverts unless kept", {"display": "1, 2, secondary or a monitor name"},
      lambda display: disp().set_primary(display),
      lambda a: (3, f"make {_display_identity(a.get('display', ''))} the main display (reverts in 20 s unless you keep it)"))
    T("window.to_display", "Move a window to a specific display (blank title = the window in front)",
      {"display": "1, 2, primary, left, right or a monitor name", "title?": "part of the window title", "position?": "same|maximize|left|right|top|bottom|center"},
      lambda display, title="", position="same": disp().move_window(display, title, position), 1)
    T("layout.save", "Save where the open windows are as a named layout ('save this layout as coding')", {"name": "layout name"},
      lambda name: ws().save(name), 1)
    T("layout.restore", "Put the open windows back where a saved layout had them (does not open or close apps)", {"name": "layout name"},
      lambda name: ws().restore(name), 1)
    T("layout.list", "List saved window layouts", {}, lambda: ws().list(), 0)
    T("layout.delete", "Delete a saved window layout", {"name": "layout name"}, lambda name: ws().delete(name), 1)

    # ---- audio endpoints
    T("audio.devices", "List speakers/headphones and microphones Windows knows, their state, and which one is the default", {"all?": "true to include unplugged/disabled"},
      lambda all=False: audio().report(str(all).lower() in ("1", "true", "yes")), 0)
    T("audio.set_default", "Make a speaker/headphones or microphone the Windows default (read back afterwards)",
      {"kind": "output (speakers/headphones) | input (microphone)", "name": "part of the device name", "roles?": "all | default | communications"},
      lambda kind, name, roles="all": audio().set_default(kind, name, roles),
      lambda a: (2, f"make {_audio_identity(a.get('kind', 'output'), a.get('name', ''))} the Windows default {a.get('kind', 'output')} device"))
    T("audio.test_tone", "Play a short test beep on a speaker (blank = the Windows default)", {"name?": "part of the speaker name"},
      lambda name="": audio().test_tone(name), 1)

    # ---- bluetooth (read-only; per-device connect/disconnect has no supported Windows API)
    def _bt():
        from .winapp import bt
        return bt.report()
    T("bluetooth.devices", "List paired Bluetooth devices, which are connected, and battery level where Windows reports it", {}, _bt, 0)

    # ---- printers and scanners
    T("printer.list", "List printers, the default printer and their status", {}, lambda: printers().report(), 0)
    T("printer.jobs", "List print jobs waiting (blank printer = every printer)", {"printer?": "printer name"},
      lambda printer="": printers().jobs_report(printer), 0)

    def _job_risk(a):
        act = str(a.get("action", "")).lower()
        what = _job_identity(a.get("printer", ""), a.get("job", "?"))
        return (3, f"CANCEL print {what}") if act in ("cancel", "delete", "remove") else (2, f"{act or 'change'} print {what}")
    T("printer.job", "Pause, resume or cancel ONE print job (cancel always asks)",
      {"action": "pause | resume | cancel", "job": "job number from printer.jobs", "printer?": "printer name (blank = default)"},
      lambda action, job, printer="": printers().job(action, printer, job), _job_risk)
    T("printer.set_default", "Make a printer the Windows default printer (read back afterwards)", {"name": "printer name"},
      lambda name: printers().set_default(name), lambda a: (2, f"make printer '{a.get('name', '')}' the default"))
    T("scanner.list", "List scanners Windows can use (WIA)", {}, lambda: printers().scanners_report(), 0)
    T("scanner.scan", "Scan one page from a WIA scanner into Pictures\\Scans (or a folder you name)", {"scanner?": "scanner name", "folder?": "where to save"},
      lambda scanner="", folder="": printers().scan(scanner, folder), lambda a: (2, f"scan a page with '{a.get('scanner') or 'the scanner'}'"))

    # ---- cameras (read-only: nothing here turns a camera on)
    def _cams():
        from .winapp import cameras
        return cameras.report()
    T("camera.list", "List cameras, whether Windows privacy settings block camera access, and which app is using the camera now", {}, _cams, 0)

    # ---- storage
    T("storage.drives", "List drives with free space, file system and type, plus the Recycle Bin size", {}, lambda: storage().drives_report(), 0)
    T("storage.largest", "The largest files inside a folder", {"path?": "folder (default your user folder)", "n?": "how many"},
      lambda path="~", n=15: storage().largest_report(path, _n(n, 15, int)), read_risk())
    T("storage.duplicates", "Find duplicate files (identical content) inside a folder; nothing is deleted", {"path?": "folder", "min_mb?": "smallest file size to check"},
      lambda path="~", min_mb=1: storage().duplicates_report(path, _n(min_mb, 1.0)), read_risk())
    T("storage.recycle_bin", "How many items and how much space are in the Recycle Bin", {}, lambda: storage().recycle_bin_report(), 0)

    def _recycle_risk(a):
        from .winapp.storage_win import describe_targets, split_paths
        level = 3
        for p in split_paths(a.get("paths", ""))[:50]:
            level = max(level, write_risk("p")({"p": p})[0])
        return level, describe_targets(a.get("paths", ""))
    T("storage.recycle", "Move exact files/folders you named to the Recycle Bin (always asks; restorable). Separate several paths with |",
      {"paths": "full path(s), separated by |"}, lambda paths: storage().recycle(paths), _recycle_risk)


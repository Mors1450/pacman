"""Device control: displays, window layouts, audio endpoints, Bluetooth, printers/scanners, cameras, storage.

Two kinds of tests live here:
  * Unit tests with FAKE Windows layers (classes named Fake*). They check Pakman's own logic: target resolution, CDS_TEST-before-
    apply, revert-unless-confirmed, read-back verification, refusal rules. They are NOT evidence that Windows behaves this way.
  * RealWindows* classes (skipUnless os.name == "nt") call the real Windows APIs read-only or as safe round trips (test a mode
    with CDS_TEST, set the default printer/speaker to the one that is already default, recycle a throw-away file). They run in
    GitHub Actions windows-latest through windows/build.ps1 and are the CI-Windows evidence."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from base import PMCase  # noqa: E402

from pacman_ai.db import Database  # noqa: E402
from pacman_ai.winapp import audiodev, bt, cameras, displays as D, printers as PR, storage_win as SW, winps, workspaces as WS  # noqa: E402

WIN = os.name == "nt"


# ================================================================================================ winps
class StructuredPowerShell(unittest.TestCase):
    def test_arguments_travel_as_data_not_script_text(self):
        hostile = "x'; Remove-Item C:\\ -Recurse; $(calc) `\" & whoami"
        seen = {}

        def fake_run(argv, **kw):                                   # FAKE subprocess.run
            seen["argv"], seen["env"] = argv, kw["env"]
            return subprocess.CompletedProcess(argv, 0, '{"ok": true}', "")
        out = winps.run_json("@{ ok = $true } | ConvertTo-Json -Compress", {"name": hostile}, runner=fake_run)
        self.assertEqual(out, {"ok": True})
        script = base64.b64decode(seen["argv"][-1]).decode("utf-16-le")
        self.assertNotIn("Remove-Item", script)
        self.assertEqual(seen["argv"][-2], "-EncodedCommand")
        self.assertEqual(json.loads(base64.b64decode(seen["env"][winps.ENV]))["name"], hostile)

    def test_errors_and_garbage_are_reported_not_swallowed(self):
        err = lambda *a, **k: subprocess.CompletedProcess([], 0, '{"__error": "Access is denied."}', "")  # noqa: E731
        with self.assertRaisesRegex(RuntimeError, "Access is denied"):
            winps.run_json("x", runner=err)
        junk = lambda *a, **k: subprocess.CompletedProcess([], 0, "not json", "")  # noqa: E731
        with self.assertRaisesRegex(RuntimeError, "isn't JSON"):
            winps.run_json("x", runner=junk)

        def slow(*a, **k):
            raise subprocess.TimeoutExpired("powershell", 1)
        with self.assertRaisesRegex(RuntimeError, "didn't answer"):
            winps.run_json("x", runner=slow)
        self.assertEqual(winps.as_list({"a": 1}), [{"a": 1}])
        self.assertEqual(winps.as_list(None), [])


# ================================================================================================ displays
class FakeDisplayApi:
    """FAKE Windows display layer: two monitors, a driver mode list, and a ChangeDisplaySettingsEx that records calls."""

    def __init__(self, refuse_test=False, ignore_apply=False):
        self.mode = {r"\\.\DISPLAY1": {"width": 2560, "height": 1440, "hz": 144, "bpp": 32, "orientation": 0, "x": 0, "y": 0},
                     r"\\.\DISPLAY2": {"width": 1920, "height": 1080, "hz": 60, "bpp": 32, "orientation": 0, "x": 2560, "y": 0}}
        self.saved = json.loads(json.dumps(self.mode))
        self.primary = r"\\.\DISPLAY1"
        self.calls = []
        self.refuse_test, self.ignore_apply = refuse_test, ignore_apply
        self.queued = {}
        self.windows = {}

    def adapters(self):
        return [{"device": d, "adapter": "Fake GPU", "flags": D.ATTACHED | (D.PRIMARY if d == self.primary else 0), "monitor_string": "Generic PnP Monitor",
                 "monitor_id": f"\\\\?\\DISPLAY#DEL{i}#5&abc&0&UID{i}#{{e6f07b5f}}"} for i, d in enumerate(sorted(self.mode), 1)] + \
            [{"device": r"\\.\DISPLAY9", "adapter": "Fake GPU", "flags": 0, "monitor_string": "", "monitor_id": ""}]

    def current_mode(self, dev):
        return dict(self.mode[dev]) if dev in self.mode else None

    def modes(self, dev):
        base = [(3840, 2160), (2560, 1440), (1920, 1080), (1280, 720)] if dev.endswith("1") else [(1920, 1080), (1280, 720)]
        return [{"width": w, "height": h, "hz": hz, "orientation": 0} for w, h in base for hz in ((60, 144) if dev.endswith("1") else (60, 75))]

    def monitors(self):
        return [{"hmonitor": 100 + i, "device": d, "primary": d == self.primary, "dpi": 144 if d.endswith("1") else 96,
                 "rect": (m["x"], m["y"], m["width"], m["height"]), "work": (m["x"], m["y"], m["width"], m["height"] - 40)}
                for i, (d, m) in enumerate(sorted(self.mode.items()), 1)]

    def monitor_names(self):
        return {"DISPLAY\\DEL1\\5&ABC&0&UID1_0": "DELL U2720Q"}

    def change(self, device, mode, flags):
        self.calls.append((device, dict(mode) if mode else None, flags))
        if device is None:
            for dev, pos in self.queued.items():
                self.mode[dev].update(pos)
            self.queued = {}
            return 0
        if flags & D.CDS_TEST:
            return -2 if self.refuse_test else 0
        if flags & D.CDS_SET_PRIMARY:
            self.primary = device
        if flags & D.CDS_NORESET:
            self.queued[device] = {k: mode[k] for k in ("x", "y") if k in mode}
            return 0
        if not self.ignore_apply:
            self.mode[device].update({k: v for k, v in mode.items() if v is not None})
        if flags & D.CDS_UPDATEREGISTRY:
            self.saved[device] = dict(self.mode[device])
        return 0

    def foreground(self):
        return 7

    def window_monitor(self, hwnd):
        return self.windows.get(hwnd, {}).get("mon", 101)

    def window_rect(self, hwnd):
        return self.windows.get(hwnd, {}).get("rect", (100, 100, 800, 600))

    def window_state(self, hwnd):
        return "normal"

    def place(self, hwnd, rect, state="normal"):
        mon = next((m["hmonitor"] for m in self.monitors() if m["rect"][0] <= rect[0] < m["rect"][0] + m["rect"][2]), 101)
        self.windows[hwnd] = {"rect": tuple(rect), "mon": mon}


class FakeTimer:
    """FAKE threading.Timer: never fires by itself; the test calls fire()."""
    made = []

    def __init__(self, secs, fn, args=()):
        self.secs, self.fn, self.args, self.cancelled = secs, fn, args, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.fn(*self.args)


class Displays(unittest.TestCase):
    def setUp(self):
        FakeTimer.made = []
        self.api = FakeDisplayApi()
        self.d = D.Displays(api=self.api, timer=FakeTimer)

    def test_enumeration_numbers_left_to_right_with_names_scaling_and_primary(self):
        ds = self.d.list()
        self.assertEqual([x["device"] for x in ds], [r"\\.\DISPLAY1", r"\\.\DISPLAY2"])      # the detached DISPLAY9 is left out
        self.assertEqual(ds[0]["name"], "DELL U2720Q")
        self.assertEqual(ds[1]["name"], "Generic PnP Monitor")
        self.assertTrue(ds[0]["primary"])
        self.assertEqual(ds[0]["scale_pct"], 150)
        self.assertEqual(ds[1]["hz"], 60)
        self.assertIn("Display 1 (primary): DELL U2720Q", self.d.report())

    def test_resolve_names(self):
        ds = self.d.list()
        for name, dev in (("", "1"), ("primary", "1"), ("2", "2"), ("display 2", "2"), ("second", "2"), ("secondary", "2"), ("right", "2"),
                          ("dell", "1"), (r"\\.\DISPLAY2", "2")):
            self.assertTrue(D.resolve(ds, name)["device"].endswith(dev), name)
        with self.assertRaisesRegex(RuntimeError, "no display 3"):
            D.resolve(ds, "3")
        with self.assertRaisesRegex(RuntimeError, "no display matches"):
            D.resolve(ds, "samsung")

    def test_plan_mode_checks_driver_list_and_swaps_sides_for_portrait(self):
        cur = self.api.current_mode(r"\\.\DISPLAY2")
        avail = self.api.modes(r"\\.\DISPLAY2")
        self.assertEqual(D.plan_mode(cur, avail, orientation=1), {"width": 1080, "height": 1920, "hz": 60, "orientation": 1})
        self.assertEqual(D.plan_mode(cur, avail, hz=75)["hz"], 75)
        with self.assertRaisesRegex(ValueError, "isn't offered"):
            D.plan_mode(cur, avail, 3840, 2160)
        with self.assertRaisesRegex(ValueError, "144 Hz isn't offered"):
            D.plan_mode(cur, avail, hz=144)
        with self.assertRaisesRegex(ValueError, "both width and height"):
            D.plan_mode(cur, avail, width=1280)
        with self.assertRaises(ValueError):
            D.parse_orientation("sideways")

    def test_change_tests_first_applies_dynamically_and_saves_only_when_kept(self):
        out = self.d.change("2", 1280, 720)
        self.assertIn("now 1280x720 @ 60 Hz", out)
        self.assertIn("read back", out)
        dev = r"\\.\DISPLAY2"
        self.assertEqual(self.api.calls[0][2], D.CDS_TEST)                                     # test first
        self.assertEqual(self.api.calls[1][2], 0)                                              # then a temporary change
        self.assertEqual(self.api.saved[dev]["width"], 1920)                                   # not saved yet
        with self.assertRaisesRegex(RuntimeError, "waiting"):
            self.d.change("1", 1920, 1080)                                                     # one pending change at a time
        self.assertIn("Kept", self.d.confirm())
        self.assertEqual(self.api.saved[dev]["width"], 1280)
        self.assertTrue(FakeTimer.made[0].cancelled)

    def test_unconfirmed_change_reverts_by_itself(self):
        self.d.change("2", orientation="portrait")
        self.assertEqual(self.api.mode[r"\\.\DISPLAY2"]["orientation"], 1)
        FakeTimer.made[0].fire()
        self.assertEqual(self.api.mode[r"\\.\DISPLAY2"]["orientation"], 0)
        self.assertEqual(self.api.mode[r"\\.\DISPLAY2"]["width"], 1920)
        self.assertIsNone(self.d.pending)
        self.assertIn("nothing to undo", self.d.undo())

    def test_undo_restores(self):
        self.d.change("1", hz=60)
        self.assertIn("back the way it was", self.d.undo())
        self.assertEqual(self.api.mode[r"\\.\DISPLAY1"]["hz"], 144)

    def test_driver_refusal_changes_nothing(self):
        api = FakeDisplayApi(refuse_test=True)
        d = D.Displays(api=api, timer=FakeTimer)
        with self.assertRaisesRegex(RuntimeError, "Nothing was changed"):
            d.change("1", 1920, 1080)
        self.assertEqual([c[2] for c in api.calls], [D.CDS_TEST])

    def test_change_that_does_not_read_back_is_a_failure(self):
        api = FakeDisplayApi(ignore_apply=True)
        d = D.Displays(api=api, timer=FakeTimer)
        with self.assertRaisesRegex(RuntimeError, "didn't apply"):
            d.change("1", 1920, 1080)
        self.assertIsNone(d.pending)

    def test_already_in_that_mode(self):
        self.assertIn("already", self.d.change("1", 2560, 1440, 144))
        self.assertEqual(self.api.calls, [])

    def test_set_primary_moves_origin_and_can_revert(self):
        out = self.d.set_primary("2")
        self.assertIn("now the main display", out)
        self.assertEqual(self.api.primary, r"\\.\DISPLAY2")
        self.assertEqual((self.api.mode[r"\\.\DISPLAY2"]["x"], self.api.mode[r"\\.\DISPLAY1"]["x"]), (0, -2560))
        FakeTimer.made[0].fire()
        self.assertEqual(self.api.primary, r"\\.\DISPLAY1")
        self.assertEqual(self.api.mode[r"\\.\DISPLAY2"]["x"], 2560)
        self.assertIn("already the main", self.d.set_primary("1"))

    def test_window_geometry_on_another_monitor(self):
        self.assertEqual(D.target_rect((100, 100, 800, 600), (0, 0, 2560, 1400), (2560, 0, 1920, 1040)), (2635, 74, 600, 446))
        r = D.target_rect((0, 0, 5000, 5000), (0, 0, 2560, 1400), (2560, 0, 1920, 1040))
        self.assertLessEqual(r[2], 1920)
        self.assertEqual(D.pnp_prefix("\\\\?\\DISPLAY#DEL4104#5&2a&0&UID4352#{e6f}"), "DISPLAY\\DEL4104\\5&2A&0&UID4352")

    def test_move_window_verifies_it_landed(self):
        out = self.d.move_window("2")
        self.assertIn("display 2", out)
        self.assertEqual(self.api.windows[7]["mon"], 102)


class Layouts(unittest.TestCase):
    def test_save_and_restore_reads_back(self):
        api = FakeDisplayApi()
        tmp = tempfile.mkdtemp()
        db = Database(os.path.join(tmp, "t.db"))
        wins = [{"hwnd": 1, "exe": "code.exe", "title": "proj - VS Code", "rect": (0, 0, 1280, 1400), "state": "normal", "hmonitor": 101},
                {"hwnd": 2, "exe": "chrome.exe", "title": "Docs", "rect": (2560, 0, 1920, 1040), "state": "normal", "hmonitor": 102}]
        w = WS.Workspaces(db, api=api, windows=lambda: wins)                 # FAKE window list
        self.assertIn("2 window(s)", w.save("Coding layout"))
        self.assertIn("coding", w.list())
        moved = [dict(x, rect=(10, 10, 300, 300)) for x in wins] + [{"hwnd": 3, "exe": "notepad.exe", "title": "n", "rect": (0, 0, 1, 1),
                                                                     "state": "normal", "hmonitor": 101}]
        w._windows = lambda: moved
        out = w.restore("coding")
        self.assertIn("2 window(s) moved and checked", out)
        self.assertEqual(api.windows[2]["rect"], (2560, 0, 1920, 1040))
        self.assertNotIn(3, api.windows)                                      # windows that weren't saved are left alone
        w._windows = lambda: moved[:1]
        self.assertIn("not open, so not moved: chrome", w.restore("coding"))
        self.assertIn("Deleted", w.delete("coding"))
        with self.assertRaises(ValueError):
            WS.norm("  ")


# ================================================================================================ audio endpoints
class FakeCoreAudio:
    """FAKE Core Audio + IPolicyConfig. `sticky=False` simulates Windows ignoring the change."""

    def __init__(self, sticky=True):
        self.eps = {audiodev.RENDER: [{"id": "{0.0.0}.{spk}", "name": "Speakers (Realtek(R) Audio)", "description": "Speakers", "interface": "Realtek(R) Audio", "state": "active"},
                                      {"id": "{0.0.0}.{hp}", "name": "Headphones (WH-1000XM4)", "description": "Headphones", "interface": "WH-1000XM4", "state": "active"},
                                      {"id": "{0.0.0}.{tv}", "name": "LG TV (NVIDIA High Definition Audio)", "description": "LG TV", "interface": "NVIDIA", "state": "unplugged"}],
                    audiodev.CAPTURE: [{"id": "{0.0.1}.{mic}", "name": "Microphone (Blue Yeti)", "description": "Microphone", "interface": "Blue Yeti", "state": "active"}]}
        self.dflt = {(audiodev.RENDER, r): "{0.0.0}.{spk}" for r in (0, 1, 2)} | {(audiodev.CAPTURE, r): "{0.0.1}.{mic}" for r in (0, 1, 2)}
        self.sticky = sticky
        self.sets = []

    def endpoints(self, flow):
        return [dict(e) for e in self.eps[flow]]

    def default_id(self, flow, role=0):
        return self.dflt[(flow, role)]

    def set_default(self, dev_id, role):
        self.sets.append((dev_id, role))
        if self.sticky:
            flow = audiodev.RENDER if "{0.0.0}" in dev_id else audiodev.CAPTURE
            self.dflt[(flow, role)] = dev_id


class AudioEndpoints(unittest.TestCase):
    def test_report_marks_defaults_and_hides_unplugged(self):
        a = audiodev.AudioDevices(api=FakeCoreAudio())
        r = a.report()
        self.assertIn("Speakers (Realtek(R) Audio)  <- DEFAULT, calls default", r)
        self.assertNotIn("LG TV", r)
        self.assertIn("LG TV (NVIDIA High Definition Audio) [unplugged]", a.report(True))

    def test_set_default_reads_back_every_role(self):
        api = FakeCoreAudio()
        a = audiodev.AudioDevices(api=api)
        out = a.set_default("output", "headphones")
        self.assertIn("now 'Headphones (WH-1000XM4)'", out)
        self.assertEqual(sorted(r for _i, r in api.sets), [0, 1, 2])
        self.assertIn("already", a.set_default("speaker", "wh-1000"))
        self.assertIn("communications", audiodev.AudioDevices(api=FakeCoreAudio()).set_default("output", "headphones", "communications"))

    def test_change_that_does_not_stick_is_reported(self):
        out = audiodev.AudioDevices(api=FakeCoreAudio(sticky=False)).set_default("output", "headphones")
        self.assertIn("Didn't fully work", out)

    def test_pick_refuses_ambiguous_unplugged_and_unknown(self):
        eps = FakeCoreAudio().endpoints(audiodev.RENDER)
        with self.assertRaisesRegex(RuntimeError, "more than one"):
            audiodev.pick(eps, "s (")
        with self.assertRaisesRegex(RuntimeError, "unplugged"):
            audiodev.pick(eps, "lg tv")
        with self.assertRaisesRegex(RuntimeError, "no active device"):
            audiodev.pick(eps, "airpods")
        with self.assertRaises(ValueError):
            audiodev.kind_flow("video")

    def test_test_tone_checks_which_device_played(self):
        def fake_helper(argv, **kw):                                          # FAKE audio helper process
            rep = argv[argv.index("--report-file") + 1]
            dev = argv[argv.index("--device") + 1] if "--device" in argv else "Speakers (Realtek(R) Audio)"
            Path(rep).write_text(json.dumps({"device": dev, "bytes": 26460, "seconds": 0.6}), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")
        a = audiodev.AudioDevices(api=FakeCoreAudio(), run=fake_helper)
        self.assertIn("on 'Headphones (WH-1000XM4)'", a.test_tone("headphones"))
        bad = lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "", "selected speaker is unavailable")  # noqa: E731
        self.assertIn("didn't play", audiodev.AudioDevices(api=FakeCoreAudio(), run=bad).test_tone("headphones"))


# ================================================================================================ bluetooth
class Bluetooth(unittest.TestCase):
    RAW = {"radio": "On", "errors": [],
           "devices": [{"name": "WH-1000XM4", "type": "classic", "id": "x1", "connected": True, "address": "38184C0A1B2C", "category": "AudioVideo/Headphones"},
                       {"name": "WH-1000XM4", "type": "le", "id": "x2", "connected": False, "address": "38184C0A1B2C", "category": "Headphones"},
                       {"name": "MX Master 3", "type": "le", "id": "x3", "connected": False, "address": "D1E2F3A4B5C6", "category": "15/2"}],
           "battery": {"instance": "BTHENUM\\{0000111E-0000-1000-8000-00805F9B34FB}_LOCALMFG&0002\\7&2A&0&38184C0A1B2C_C00000000", "name": "x", "percent": 70}}

    def test_merge_one_row_per_device_with_battery(self):
        info = bt.merge(self.RAW)
        self.assertEqual(len(info["devices"]), 2)
        hp = info["devices"][0]
        self.assertEqual((hp["name"], hp["connected"], hp["battery"], hp["kind"]), ("WH-1000XM4", True, 70, "audio"))
        self.assertEqual(info["devices"][1]["kind"], "mouse")
        text = bt.describe(info)
        self.assertIn("38:18:4C:0A:1B:2C) - connected, battery 70%", text)
        self.assertIn("isn't something Windows lets other apps do", text)

    def test_runner_and_radio_states(self):
        fake = lambda *a, **k: subprocess.CompletedProcess([], 0, json.dumps({"radio": "Off", "devices": [], "battery": [], "errors": []}), "")  # noqa: E731
        self.assertIn("Bluetooth is OFF", bt.report(runner=fake))
        self.assertEqual(bt.address_in("BTHLE\\DEV_D1E2F3A4B5C6\\7&1"), "D1E2F3A4B5C6")


# ================================================================================================ printers
class FakeSpooler:
    """FAKE Windows print spooler answering the printers module's fixed scripts."""

    def __init__(self, sticky=True):
        self.printers = [{"name": "HP LaserJet M404", "default": True, "offline": False, "status": 3, "jobs": 1, "network": True},
                         {"name": "Microsoft Print to PDF", "default": False, "offline": False, "status": 3, "jobs": 0, "network": False}]
        self.jobs = {"HP LaserJet M404": [{"id": 12, "document": "essay.docx", "user": "me", "status": "", "pages": 3, "printed": 0, "size": 1, "submitted": "2026-12-08 10:00"}]}
        self.sticky = sticky
        self.seen = []

    def __call__(self, script, args, timeout=30):
        self.seen.append((script, args))
        if script is PR.LIST:
            return [dict(p) for p in self.printers]
        if script is PR.JOBS:
            return [dict(j) for j in self.jobs.get(args["printer"], [])]
        if script is PR.SET_DEFAULT:
            if self.sticky:
                for p in self.printers:
                    p["default"] = p["name"] == args["name"]
            return {"code": 0}
        if script is PR.JOB_ACTION:
            js = self.jobs[args["printer"]]
            j = next(x for x in js if x["id"] == args["id"])
            if args["action"] == "cancel":
                js.remove(j)
            else:
                j["status"] = "Paused" if args["action"] == "pause" else ""
            return {"done": True}
        if script is PR.SCANNERS:
            return []
        raise AssertionError("unexpected script")


class Printers(unittest.TestCase):
    def setUp(self):
        PR.time.sleep = lambda s: None
        self.addCleanup(setattr, PR.time, "sleep", time.sleep)

    def test_list_and_default_with_readback(self):
        sp = FakeSpooler()
        p = PR.Printers(run=sp, reg=False or _NoReg())
        self.assertIn("HP LaserJet M404 (DEFAULT) - idle, 1 job(s) waiting", p.report())
        self.assertIn("now the default printer (read back", p.set_default("pdf"))
        self.assertIn("already", p.set_default("Microsoft Print to PDF"))
        p2 = PR.Printers(run=FakeSpooler(sticky=False), reg=_NoReg())
        self.assertIn("didn't make", p2.set_default("pdf"))
        with self.assertRaisesRegex(RuntimeError, "no printer matches"):
            p.resolve("canon")

    def test_job_pause_resume_cancel_are_verified(self):
        sp = FakeSpooler()
        p = PR.Printers(run=sp, reg=_NoReg())
        self.assertIn("job 12: essay.docx", p.jobs_report())
        self.assertIn("Paused job 12", p.job("pause", "", 12))
        self.assertIn("Resumed job 12", p.job("resume", "hp", "#12"))
        self.assertIn("no longer in the queue", p.job("cancel", "", 12))
        self.assertIn("no job 12", p.job("cancel", "", 12))
        with self.assertRaises(ValueError):
            p.job("print", "", 1)
        job_args = [a for s, a in sp.seen if s is PR.JOB_ACTION]
        self.assertEqual(job_args[0], {"printer": "HP LaserJet M404", "id": 12, "action": "pause"})   # exact printer name passed as data

    def test_no_scanner_is_said_honestly(self):
        p = PR.Printers(run=FakeSpooler(), reg=_NoReg())
        self.assertIn("No scanners", p.scanners_report())
        self.assertIn("no WIA scanner", p.scan())


class _NoReg:
    """FAKE winreg with no LegacyDefaultPrinterMode value."""
    HKEY_CURRENT_USER = 1

    def OpenKey(self, *a):
        raise OSError("missing")


# ================================================================================================ cameras
class FakeReg:
    """FAKE winreg: {(hive, path): {value: data}}, subkeys derived from paths."""
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = 2, 1

    def __init__(self, data):
        self.data = data

    class _K:
        def __init__(self, hive, path):
            self.hive, self.path = hive, path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, hive, path, *a):
        if not any(h == hive and (p == path or p.startswith(path + "\\")) for h, p in self.data):
            raise OSError("no key")
        return self._K(hive, path)

    def QueryValueEx(self, k, name):
        v = self.data.get((k.hive, k.path), {})
        if name not in v:
            raise OSError("no value")
        return v[name], 1

    def EnumKey(self, k, i):
        subs = sorted({p[len(k.path) + 1:].split("\\")[0] for h, p in self.data if h == k.hive and p.startswith(k.path + "\\")})
        if i >= len(subs):
            raise OSError("done")
        return subs[i]


class Cameras(unittest.TestCase):
    def test_privacy_switches_in_order(self):
        C, U, M = cameras.CONSENT, FakeReg.HKEY_CURRENT_USER, FakeReg.HKEY_LOCAL_MACHINE
        self.assertFalse(cameras.privacy(FakeReg({}))["blocked"])
        pc = cameras.privacy(FakeReg({(M, C): {"Value": "Deny"}, (U, C): {"Value": "Allow"}}))
        self.assertTrue(pc["blocked"])
        self.assertIn("whole PC", pc["why"])
        self.assertIn("desktop apps", cameras.privacy(FakeReg({(U, C + "\\NonPackaged"): {"Value": "Deny"}}))["why"])

    def test_in_use_and_report(self):
        C, U = cameras.CONSENT, FakeReg.HKEY_CURRENT_USER
        reg = FakeReg({(U, C): {"Value": "Allow"},
                       (U, C + "\\Microsoft.WindowsCamera_8wekyb3d8bbwe"): {"LastUsedTimeStart": 5, "LastUsedTimeStop": 0},
                       (U, C + "\\NonPackaged"): {"Value": "Allow"},
                       (U, C + "\\NonPackaged\\C:#Program Files#Zoom#Zoom.exe"): {"LastUsedTimeStart": 5, "LastUsedTimeStop": 9}})
        self.assertEqual(cameras.in_use(reg), ["Microsoft.WindowsCamera"])
        fake = lambda script, args, timeout=30: [{"name": "Integrated Webcam", "status": "OK", "class": "Camera"}]  # noqa: E731
        r = cameras.report(run=fake, reg=reg)
        self.assertIn("Integrated Webcam - ready", r)
        self.assertIn("In use right now by: Microsoft.WindowsCamera", r)


# ================================================================================================ storage
class FakeStorageApi:
    """FAKE drives/Recycle Bin. to_recycle_bin really removes the file, like Windows moving it away."""

    def __init__(self, kind="fixed"):
        self.kind, self.bin = kind, {"items": 3, "bytes": 1000}

    def drives(self):
        return [{"root": "C:\\", "type": "fixed", "label": "OS", "filesystem": "NTFS", "total": 500 << 30, "free": 100 << 30, "ready": True},
                {"root": "E:\\", "type": "CD/DVD", "label": "", "filesystem": "", "total": None, "free": None, "ready": False}]

    def recycle_bin(self, root=None):
        return dict(self.bin)

    def drive_type(self, root):
        return self.kind

    def to_recycle_bin(self, path):
        p = Path(path)
        if p.is_dir():
            import shutil
            shutil.rmtree(p)
        else:
            p.unlink()
        self.bin["items"] += 1
        return 0, False


class Storage(PMCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.home) / "user"
        (self.root / "Downloads" / "sub").mkdir(parents=True)
        self.big = self.root / "Downloads" / "big.bin"
        self.big.write_bytes(b"a" * 300_000)
        (self.root / "Downloads" / "sub" / "copy.bin").write_bytes(b"a" * 300_000)
        (self.root / "Downloads" / "small.txt").write_bytes(b"b" * 10)

    def test_largest_and_duplicates(self):
        rows, _early = SW.largest_files(str(self.root), 2)
        self.assertEqual([s for s, _p in rows], [300_000, 300_000])
        groups, _ = SW.duplicates(str(self.root), min_bytes=1000)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["paths"]), 2)
        self.assertEqual(groups[0]["wasted"], 300_000)

    @unittest.skipIf(WIN, "creating symlinks needs Developer Mode on Windows")
    def test_scans_skip_links(self):
        os.symlink(self.root / "Downloads", self.root / "loop")
        rows, _ = SW.largest_files(str(self.root), 10)
        self.assertFalse(any("loop" in p for _s, p in rows))
        with self.assertRaisesRegex(ValueError, "link"):
            SW.check_recyclable(str(self.root / "loop"), home=self.root, protected=[])

    def test_recycle_refusals(self):
        chk = lambda p: SW.check_recyclable(p, home=self.root, protected=[str(self.root / "Downloads" / "sub")])  # noqa: E731
        for bad, why in (("big.bin", "full path"), (str(self.root), "whole personal folder"), (str(self.root / "Downloads"), "whole personal folder"),
                         (str(Path(self.home) / "elsewhere.txt"), "doesn't exist"), (str(self.root / "Downloads" / "sub" / "copy.bin"), "protected")):
            with self.assertRaisesRegex(ValueError, why):
                chk(bad)
        (Path(self.home) / "outside.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "outside your user folder"):
            chk(str(Path(self.home) / "outside.txt"))
        real, size = chk(str(self.big))
        self.assertEqual(size, 300_000)

    def test_recycle_moves_only_exact_items_and_verifies(self):
        api = FakeStorageApi()
        st = SW.Storage(api=api)
        orig = SW.check_recyclable
        SW.check_recyclable = lambda p: orig(p, home=self.root, protected=[])
        self.addCleanup(setattr, SW, "check_recyclable", orig)
        out = st.recycle(f"{self.big} | {self.root / 'nope.txt'}")
        self.assertIn("Moved 1 item(s)", out)
        self.assertIn("Recycle Bin count went up", out)
        self.assertIn("nope.txt: ", out)
        self.assertFalse(self.big.exists())
        self.assertTrue((self.root / "Downloads" / "small.txt").exists())
        usb = SW.Storage(api=FakeStorageApi(kind="removable"))
        out = usb.recycle(str(self.root / "Downloads" / "small.txt"))
        self.assertIn("no Recycle Bin I can use", out)
        self.assertTrue((self.root / "Downloads" / "small.txt").exists())
        with self.assertRaises(ValueError):
            st.recycle("")

    def test_reports_and_proposal(self):
        st = SW.Storage(api=FakeStorageApi())
        r = st.drives_report()
        self.assertIn("C:\\ OS - fixed, NTFS, 80% used", r)
        self.assertIn("E:\\ (CD/DVD) - not ready", r)
        self.assertIn("3 item(s)", st.recycle_bin_report())
        old = time.time() - 100 * 86400
        os.utime(self.big, (old, old))
        prop = st.proposal(home=self.root)
        self.assertIn("Cleanup candidates (nothing has been deleted)", prop)
        self.assertIn("in Downloads untouched for 90+ days, biggest: big.bin", prop)
        self.assertTrue(self.big.exists())
        self.assertEqual(SW.split_paths("C:\\a;b.txt|C:\\c,d.txt\nC:\\e"), ["C:\\a;b.txt", "C:\\c,d.txt", "C:\\e"])


# ================================================================================================ tools + routing
class DeviceTools(PMCase):
    def test_registered_with_the_right_risk(self):
        app = self.make_app()
        app.cfg.set("security.autonomy", "balanced")
        verdict = lambda name, args: app.guardian.check(app.registry.get(name), args).verdict  # noqa: E731
        for name in ("display.list", "display.modes", "audio.devices", "bluetooth.devices", "printer.list", "printer.jobs", "scanner.list",
                     "camera.list", "storage.drives", "storage.recycle_bin", "layout.list"):
            self.assertIsNotNone(app.registry.get(name), name)
            self.assertEqual(verdict(name, {}), "allow", name)
        self.assertEqual(verdict("display.set", {"display": "2", "width": 1280, "height": 720}), "ask")
        self.assertEqual(verdict("display.primary", {"display": "2"}), "ask")
        self.assertEqual(verdict("printer.job", {"action": "cancel", "job": 3}), "ask")
        self.assertEqual(verdict("storage.recycle", {"paths": "C:\\x.txt"}), "ask")
        d = app.guardian.check(app.registry.get("storage.recycle"), {"paths": "C:\\x.txt"})
        self.assertIn("Recycle Bin", d.reason)
        self.assertIn("x.txt", d.reason)

    def test_phrases_route_without_ai(self):
        from pacman_ai.core.offline import intent
        cases = {"list my monitors": "display.list", "set the resolution of display 2 to 2560x1440 at 144hz": "display.set",
                 "rotate screen 2 to portrait": "display.set", "keep the display settings": "display.keep", "undo the display change": "display.undo",
                 "move it to my left monitor": "window.to_display", "save this layout as coding": "layout.save", "switch audio to headphones": "audio.set_default",
                 "set mic to blue yeti": "audio.set_default", "test tone": "audio.test_tone", "what's the battery of my headphones": "bluetooth.devices",
                 "cancel print job 12": "printer.job", "is my camera blocked": "camera.list", "list my drives": "storage.drives",
                 "find the largest files in my downloads folder": "storage.largest", "how full is my recycle bin": "storage.recycle_bin",
                 # neighbours that must keep their old meaning
                 "move chrome to the other monitor": "window.arrange", "find the largest files on my computer": "disk.usage",
                 "how much disk space do i have": "disk.usage", "what can i clean up": "system.cleanup_report", "fix my mic": "mic.autoconfig"}
        for phrase, tool in cases.items():
            self.assertEqual((intent(phrase) or {}).get("tool"), tool, phrase)
        self.assertEqual(intent("set resolution to 1920x1080")["args"], {"display": "", "width": 1920, "height": 1080})
        self.assertIsNone(intent("use chrome"))
        self.assertEqual(intent("find duplicate files in my pictures")["args"], {"path": "~/Pictures"})


# ================================================================================================ REAL Windows (CI-Windows evidence)
@unittest.skipUnless(WIN, "real Windows APIs")
class RealWindowsDisplays(unittest.TestCase):
    def test_structures_match_the_windows_sdk(self):
        import ctypes
        self.assertEqual(ctypes.sizeof(D.DEVMODEW), 220)
        self.assertEqual(ctypes.sizeof(D.DISPLAY_DEVICEW), 840)
        self.assertEqual(ctypes.sizeof(D.MONITORINFOEXW), 104)

    def test_enumerate_and_cds_test_the_current_mode(self):
        d = D.Displays()
        ds = d.list()
        print("\n[displays]", d.report())
        self.assertGreaterEqual(len(ds), 1)
        self.assertEqual(sum(1 for x in ds if x["primary"]), 1)
        first = ds[0]
        self.assertGreater(first["width"], 0)
        cur = d.api.current_mode(first["device"])
        self.assertTrue(any(m["width"] == cur["width"] and m["height"] == cur["height"] for m in d.api.modes(first["device"])))
        self.assertEqual(d.api.change(first["device"], {k: cur[k] for k in ("width", "height", "hz", "orientation")}, D.CDS_TEST), 0)
        self.assertIn("already", d.change(str(first["number"])))       # no-op request changes nothing


@unittest.skipUnless(WIN, "real Windows APIs")
class RealWindowsAudio(unittest.TestCase):
    def test_enumerate_and_ipolicyconfig_round_trip_on_current_default(self):
        api = audiodev.CoreAudio()
        outs = api.endpoints(audiodev.RENDER)
        ins = api.endpoints(audiodev.CAPTURE)
        print(f"\n[audio] {len(outs)} output endpoint(s), {len(ins)} input endpoint(s):", [(e["name"], e["state"]) for e in outs + ins])
        cur = api.default_id(audiodev.RENDER, audiodev.CONSOLE)
        if not cur:
            self.skipTest("this Windows machine has no default playback device (no audio endpoint on the CI runner)")
        api.set_default(cur, audiodev.CONSOLE)                                # undocumented IPolicyConfig: set to what it already is
        self.assertEqual(api.default_id(audiodev.RENDER, audiodev.CONSOLE), cur)


@unittest.skipUnless(WIN, "real Windows APIs")
class RealWindowsPrintersCamerasBluetooth(unittest.TestCase):
    def test_printers_list_and_default_round_trip(self):
        p = PR.Printers()
        ps = p.printers()
        print("\n[printers]", p.report())
        dflt = next((x for x in ps if x["default"]), None)
        if not dflt:
            self.skipTest("no default printer on this machine")
        res = winps.run_json(PR.SET_DEFAULT, {"name": dflt["name"]})
        self.assertEqual(res["code"], 0)
        self.assertEqual(next(x["name"] for x in p.printers() if x["default"]), dflt["name"])
        print("[print jobs]", p.jobs_report())
        print("[scanners]", p.scanners_report())

    def test_cameras_and_privacy_read(self):
        print("\n[cameras]", cameras.report())
        st = cameras.status()
        self.assertTrue(st["supported"])
        self.assertIn("blocked", st["privacy"])

    def test_bluetooth_read(self):
        info = bt.devices()                                        # the WinRT queries must load and run, radio or not
        print("\n[bluetooth]", bt.describe(info), info.get("errors"))
        self.assertFalse([e for e in info["errors"] if str(e).startswith(("classic:", "le:"))], info["errors"])
        self.assertIn(info["radio"] or "none", ("On", "Off", "none", "Disabled", "Unknown", ""))


@unittest.skipUnless(WIN, "real Windows APIs")
class RealWindowsStorage(unittest.TestCase):
    def test_drives_and_recycle_bin(self):
        s = SW.Storage()
        print("\n[storage]", s.drives_report())
        roots = [d["root"].upper() for d in s.api.drives()]
        self.assertIn((os.environ.get("SystemDrive", "C:") + "\\").upper(), roots)
        self.assertIsNotNone(s.api.recycle_bin())

    def test_recycle_a_throwaway_file_for_real(self):
        s = SW.Storage()
        f = Path.home() / f"pakman-recycle-test-{os.getpid()}-{int(time.time())}.txt"
        f.write_text("Pakman CI recycle test - safe to delete")
        if s.api.drive_type(f.anchor) != "fixed" or s.api.recycle_bin(f.anchor) is None:
            f.unlink()
            self.skipTest("the user folder isn't on a fixed drive with a Recycle Bin")
        out = s.recycle(str(f))
        print("[recycle]", out)
        self.assertIn("Moved 1 item(s)", out)
        self.assertFalse(f.exists())


@unittest.skipUnless(WIN, "real Windows APIs")
class RealWindowsStructuredPowerShell(unittest.TestCase):
    def test_hostile_argument_round_trips_as_data(self):
        hostile = "x'; Write-Output pwned; $(Get-Date) `\" & whoami"
        self.assertEqual(winps.run_json("@{ v = [string]$A.v } | ConvertTo-Json -Compress", {"v": hostile})["v"], hostile)


if __name__ == "__main__":
    unittest.main()

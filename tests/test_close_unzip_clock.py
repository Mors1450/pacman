"""Closing an app's windows with a check (winapp/closeapp.py), unzipping safely (computer/zipper.unzip_path), the world
clock (intel/worldclock.py), and deleting a file by its bare name. Window tests use FAKE window lists (labelled); the
real-Windows run is in test_close_unzip_clock_win.py. Zip files are real."""
import datetime as dt
import os
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from base import PMCase

from pacman_ai.computer import zipper as Z
from pacman_ai.core import offline
from pacman_ai.intel import worldclock as W
from pacman_ai.winapp import closeapp as C


class CloseAll(unittest.TestCase):
    """Fake windows (mock): what gets WM_CLOSE, what is left alone, what is reported."""
    def run_close(self, wins, procs, classes=None, pids=None, stays=(), prompts=None, cfg=None, app="notepad"):
        posted, alive = [], {h for h, _ in wins}

        def post(h):
            posted.append(h)
            if h not in stays:
                alive.discard(h)
        r = C.close_all(app, wait=0.5, cfg=cfg, windows=lambda: wins, proc_name=lambda h: procs[h],
                        cls=lambda h: (classes or {}).get(h, "Notepad"), own_pid=999, pid_of=lambda h: (pids or {}).get(h, h),
                        post=post, alive=lambda h: h in alive, blocking=lambda h: (prompts or {}).get(h, []))
        return r, posted

    def test_only_that_programs_windows_and_checked(self):
        wins = [(1, "a.txt - Notepad"), (2, "b.txt - Notepad"), (3, "Notepad tips - Microsoft Edge")]
        r, posted = self.run_close(wins, {1: "notepad.exe", 2: "notepad.exe", 3: "msedge.exe"})
        self.assertEqual(posted, [1, 2])                                    # the Edge tab with 'Notepad' in its title is not touched
        self.assertEqual((r["asked"], r["closed"], r["still_open"]), (2, 2, []))
        self.assertIn("Closed 2 of 2 notepad windows (checked)", C.describe("notepad", r))

    def test_save_prompt_is_read_back_not_answered(self):
        wins = [(1, "*draft - Notepad")]
        r, _ = self.run_close(wins, {1: "notepad.exe"}, stays={1},
                              prompts={1: [{"title": "Notepad", "text": ["Do you want to save changes to draft?"],
                                            "buttons": ["Save", "Don't Save", "Cancel"]}]})
        out = C.describe("notepad", r)
        self.assertIn("Closed 0 of 1", out)
        self.assertIn("Do you want to save changes to draft? (Save / Don't Save / Cancel)", out)

    def test_never_the_shell_pakman_or_blocked_apps(self):
        wins = [(1, "Taskbar"), (2, "Documents"), (3, "Pakman")]
        r, posted = self.run_close(wins, {1: "explorer.exe", 2: "explorer.exe", 3: "explorer.exe"},
                                   classes={1: "Shell_TrayWnd", 2: "CabinetWClass", 3: "CabinetWClass"}, pids={3: 999},
                                   app="explorer")
        self.assertEqual(posted, [2])
        cfg = mock.Mock()
        cfg.get = lambda k, d=None: ["notepad"] if k == "control.blocked_apps" else []
        r, posted = self.run_close([(1, "x - Notepad")], {1: "notepad.exe"}, cfg=cfg)
        self.assertEqual(posted, [])
        self.assertIn("blocked list", C.describe("notepad", r))

    def test_responding(self):
        wins = [(1, "a - Notepad"), (2, "Inbox - Outlook")]
        kw = dict(windows=lambda: wins, proc_name=lambda h: {1: "notepad.exe", 2: "olk.exe"}[h], cls=lambda h: "X", pid_of=lambda h: h)
        self.assertIn("Notepad is responding (1 window checked)", C.responding("notepad", hung=lambda h: False, **kw))
        out = C.responding("", hung=lambda h: h == 2, **kw)
        self.assertIn("Not responding: 'Inbox - Outlook' (olk.exe)", out)
        self.assertIn("force close olk", out)
        self.assertIn("No chrome windows", C.responding("chrome", hung=lambda h: False, **kw))
        self.assertEqual(offline.intent("is chrome responding")["tool"], "app.responding")

    def test_names(self):
        self.assertEqual(C.exe_names("Chrome"), {"chrome.exe"})
        self.assertEqual(C.exe_names("all notepad windows".removeprefix("all ")), {"notepad.exe"})
        self.assertEqual(C.exe_names("foo bar"), {"foobar.exe"})


class Unzip(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = Path(tempfile.mkdtemp())

    def make(self, name, members, method=zipfile.ZIP_STORED):
        p = self.d / name
        with zipfile.ZipFile(p, "w", method) as z:
            for n, data in members.items():
                z.writestr(n, data)
        return p

    def test_into_a_new_folder_never_over_anything(self):
        p = self.make("report.zip", {"a.txt": "hi", "sub/b.txt": "yo"})
        self.assertIn("Unzipped 2 file(s)", Z.unzip_path(str(p)))
        self.assertEqual((self.d / "report" / "sub" / "b.txt").read_text(), "yo")
        Z.unzip_path(str(p))
        self.assertTrue((self.d / "report (2)" / "a.txt").is_file())        # second time: a new folder, nothing replaced

    def test_refuses_zip_slip_bombs_and_passwords(self):
        for name, members in (("slip.zip", {"../evil.txt": "x"}), ("abs.zip", {"/etc/evil": "x"}), ("drive.zip", {"C:/evil.txt": "x"})):
            with self.assertRaises(ValueError):
                Z.unzip_path(str(self.make(name, members)))
        self.assertFalse((self.d.parent / "evil.txt").exists())
        bomb = self.make("bomb.zip", {"big.bin": b"\0" * (30 * 1024 * 1024)}, zipfile.ZIP_DEFLATED)
        with self.assertRaises(ValueError) as e:
            Z.unzip_path(str(bomb))
        self.assertIn("zip bomb", str(e.exception))
        enc = self.make("pw.zip", {"a.txt": "x"})
        raw = bytearray(enc.read_bytes())                                 # set the 'encrypted' flag bit in both headers
        for sig in (b"PK\x03\x04", b"PK\x01\x02"):
            i = raw.find(sig)
            off = i + (6 if sig == b"PK\x03\x04" else 8)
            raw[off] |= 1
        enc.write_bytes(bytes(raw))
        with self.assertRaises(ValueError) as e:
            Z.unzip_path(str(enc))
        self.assertIn("password", str(e.exception))
        self.assertEqual(sorted(x.name for x in self.d.iterdir() if x.is_dir()), [])   # nothing half-extracted left behind

    def test_not_a_zip(self):
        bad = self.d / "x.zip"
        bad.write_text("nope")
        with self.assertRaises(ValueError):
            Z.unzip_path(str(bad))


class Clock(unittest.TestCase):
    def test_known_places_dst_and_ambiguity(self):
        summer = dt.datetime(2026, 7, 1, 12, 0, tzinfo=dt.timezone.utc)
        self.assertIn("1:00 PM", W.time_in("London", summer))                 # BST in July
        winter = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.timezone.utc)
        self.assertIn("12:00 PM", W.time_in("london", winter))               # GMT in January
        self.assertIn("9:00 PM", W.time_in("Tokyo", winter))
        self.assertIn("Asia/Kolkata", W.time_in("Mumbai", winter))
        self.assertIn("Europe/Lisbon", W.time_in("Europe/Lisbon", winter))
        with self.assertRaises(ValueError) as e:
            W.time_in("USA", winter)
        self.assertIn("several time zones", str(e.exception))
        with self.assertRaises(ValueError):
            W.time_in("Narnia", winter)


class Phrases(PMCase):
    def test_routes(self):
        for q, tool in (("close all notepad windows", "app.close_all"), ("quit spotify", "app.close_all"),
                        ("close the downloads window", "app.close"), ("unzip report.zip", "files.unzip"),
                        ("delete hello.txt", "fs.delete"), ("what time is it in tokyo", "system.time"),
                        ("how much ram do i have free", "system.info"), ("which apps start with windows", "startup.list")):
            self.assertEqual(offline.intent(q)["tool"], tool, q)
        self.assertIsNone(offline.intent("delete that reminder"))           # no file name: not a file delete
        self.assertEqual(offline.intent("what time is it in tokyo")["args"], {"place": "tokyo"})

    def test_delete_by_bare_name_goes_to_pakmans_trash_and_names_the_file(self):
        home = Path(self.home) / "userhome"
        (home / "Documents").mkdir(parents=True)
        (home / "Documents" / "hello.txt").write_text("x")
        from pacman_ai import paths
        for p in (mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}),
                  mock.patch.object(paths, "known_folder", lambda name: home / name.capitalize())):   # never the real folders
            p.start()
            self.addCleanup(p.stop)
        app = self.make_app()
        tool = app.registry.get("fs.delete")
        risk = tool.risk({"path": "hello.txt"})
        self.assertGreaterEqual(risk[0], 2)
        self.assertIn(str(home / "Documents" / "hello.txt"), risk[1])           # the approval names the exact file
        out = tool.fn(path="hello.txt")
        self.assertIn("moved", out)
        self.assertFalse((home / "Documents" / "hello.txt").exists())
        from pacman_ai.core.verifyact import Verifier
        v = Verifier()
        ok, why = v.check("fs.delete", {"path": "hello.txt"}, out)                  # judged on the file it really meant
        self.assertTrue(ok, why)
        self.assertIn(str(home / "Documents" / "hello.txt"), why)
        self.assertIsNone(v.check("fs.delete", {"path": "hello.txt"}, "something else"))   # a bare name alone: no false pass
        (home / "Documents" / "two.txt").write_text("x")
        ok, _ = v.check("fs.delete", {"path": str(home / "Documents" / "two.txt")}, "")
        self.assertFalse(ok)                                                      # still there: not gone
        app.registry.get("system.time")
        self.assertIn("Tokyo", app.registry.get("system.time").fn(place="Tokyo"))


if __name__ == "__main__":
    unittest.main()

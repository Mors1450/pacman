"""Windows desktop acceptance (the CLAUDE.md minimum matrix): Pakman's OWN functions drive a real Notepad, real UI Automation and
real PowerShell, and every check reads the result back from Windows (file contents, window list, process list, foreground window).
Runs on the Windows CI runner (CI-Windows evidence); skipped elsewhere. Pure helpers are tested everywhere."""
import hashlib
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from base import PMCase

WIN = os.name == "nt"


def wait_for(fn, seconds=15.0, step=0.2):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


class Helpers(unittest.TestCase):
    def test_paths_with_spaces_stay_one_argument(self):
        from pacman_ai.winapp.desktop_win import split_args
        d = tempfile.mkdtemp(prefix="jo smith ")
        self.addCleanup(shutil.rmtree, d, True)
        f = os.path.join(d, "my notes.txt")
        open(f, "w").close()
        self.assertEqual(split_args(f), [f])
        self.assertEqual(split_args(f'"{f}"'), [f])
        self.assertEqual(split_args('--new-window "two words" x'), ["--new-window", "two words", "x"])
        self.assertEqual(split_args(""), [])

    def test_emoji_become_surrogate_pairs(self):
        from pacman_ai.winapp.desktop_win import utf16_units
        self.assertEqual(utf16_units("A"), [0x41])
        self.assertEqual(utf16_units("\U0001F600"), [0xD83D, 0xDE00])       # 😀 needs two key events, not a '?'
        self.assertEqual(len(utf16_units("Größe ✓")), 7)


class OpenFileInApp(PMCase):
    def test_a_bare_file_name_is_found_in_your_folders(self):
        from unittest import mock
        from pacman_ai.computer import apps
        from pacman_ai.core import offline
        from pacman_ai.ext.registry import CallContext
        from base import AlwaysYes
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        os.makedirs(os.path.join(home, "Documents", "taxes"))
        f = os.path.join(home, "Documents", "taxes", "Budget.xlsx")
        open(f, "w").close()
        self.assertEqual(apps.locate_file("budget.xlsx", home), [os.path.normcase(os.path.abspath(f))])
        it = offline.intent("open my budget.xlsx with excel")
        self.assertEqual(it["args"], {"name": "excel", "args": "budget.xlsx"})
        app = self.make_app()
        launched = []
        with mock.patch("pathlib.Path.home", return_value=__import__("pathlib").Path(home)), \
                mock.patch.object(apps, "open_app", lambda n, a="": launched.append((n, a)) or "launched"):   # labelled fake launch
            r = app.registry.call("app.open", it["args"], CallContext(approver=AlwaysYes()))
            self.assertTrue(r.ok, r.output)
            self.assertEqual(launched, [("excel", os.path.normcase(os.path.abspath(f)))])
            open(os.path.join(home, "Documents", "budget.xlsx"), "w").close()                      # now two candidates
            r = app.registry.call("app.open", it["args"], CallContext(approver=AlwaysYes()))
            self.assertIn("Which one?", r.output)
            self.assertEqual(len(launched), 1)                                                      # never guesses between two
            r = app.registry.call("app.open", {"name": "notepad", "args": "nothere.txt"}, CallContext(approver=AlwaysYes()))
            self.assertFalse(r.ok)
            self.assertIn("couldn't find a file called nothere.txt", r.output)


class EmergencyStopWiring(PMCase):
    def test_the_app_points_typing_at_guardians_stop(self):
        from pacman_ai.winapp import desktop_win
        app = self.make_app()
        self.assertFalse(desktop_win.SHOULD_STOP())
        app.guardian.emergency_stop("test")
        self.assertTrue(desktop_win.SHOULD_STOP())
        app.guardian.resume()
        self.assertFalse(desktop_win.SHOULD_STOP())


class EmergencyStopStopsTheMicrophone(PMCase):
    def test_stop_then_resume(self):
        import threading
        from unittest import mock
        app = self.make_app()
        calls = []
        alive = threading.Event()
        holder = threading.Thread(target=alive.wait, daemon=True)            # stands in for a running listener thread
        holder.start()
        self.addCleanup(alive.set)
        fake = mock.Mock()                                                    # labelled fake voice: records stop()
        fake._thread = holder
        fake.stop.side_effect = lambda wait=4.0: calls.append("stop")
        app.voice = fake
        with mock.patch.object(type(app), "start_voice", lambda self: calls.append("start") or "ok"):
            app.guardian.emergency_stop("test")
            app._estop_voice_thread.join(5)
            self.assertEqual(calls, ["stop"])                                 # the mic stops with everything else
            app.guardian.resume()
            app._estop_voice_thread.join(5)
            self.assertEqual(calls, ["stop", "start"])                        # and comes back because it was on before

    def test_resume_does_not_turn_on_a_mic_that_was_off(self):
        from unittest import mock
        app = self.make_app()
        app.voice = None
        started = []
        with mock.patch.object(type(app), "start_voice", lambda self: started.append(1) or "ok"):
            app.guardian.emergency_stop("test")
            app.guardian.resume()
        self.assertEqual(started, [])


class VolumeLogic(unittest.TestCase):
    """control_win.volume against a labelled fake endpoint (state in a dict), so the read-back logic is tested everywhere."""

    def api(self, vol=40, muted=False, stuck=False):
        st = {"v": vol, "m": muted}
        def put(v):
            if not stuck:
                st["v"] = v
        def mute(on):
            if not stuck:
                st["m"] = on
        return st, (lambda: st["v"], put, lambda: st["m"], mute)

    def test_unmute_when_already_unmuted_stays_unmuted(self):
        from pacman_ai.winapp import control_win
        st, api = self.api(muted=False)
        self.assertEqual(control_win.volume("unmute", api=api), "unmuted (checked)")
        self.assertFalse(st["m"])

    def test_set_and_steps_are_read_back(self):
        from pacman_ai.winapp import control_win
        st, api = self.api(vol=95)
        self.assertEqual(control_win.volume("up", api=api), "volume up: 100% (checked)")
        self.assertEqual(control_win.volume("set", 30, api=api), "volume set to 30% (checked)")
        st["m"] = True
        self.assertIn("still muted", control_win.volume("set", 50, api=api))

    def test_a_change_windows_ignored_is_reported(self):
        from pacman_ai.winapp import control_win
        _st, api = self.api(vol=40, stuck=True)
        self.assertIn("reads back 40%", control_win.volume("set", 70, api=api))
        self.assertIn("still reads as not muted", control_win.volume("mute", api=api))

    def test_mute_never_falls_back_to_the_toggle_key(self):
        from pacman_ai.winapp import control_win
        def broken(*_a):
            raise RuntimeError("no endpoint")
        with self.assertRaises(RuntimeError) as cm:
            control_win.volume("unmute", api=(broken, broken, broken, broken))
        self.assertIn("toggle", str(cm.exception))


@unittest.skipUnless(WIN, "changes the real Windows volume (and puts it back)")
class RealVolume(unittest.TestCase):
    def test_set_reads_back_and_restores(self):
        from pacman_ai.winapp import control_win
        try:
            before, was_muted = control_win.get_volume(), control_win.is_muted()
        except RuntimeError as e:
            self.skipTest(f"no audio endpoint on this machine: {e}")
        try:
            target = 37 if before != 37 else 41
            self.assertIn("(checked)", control_win.volume("set", target))
            self.assertEqual(control_win.get_volume(), target)
        finally:
            control_win.set_volume(before)
            control_win.set_mute(was_muted)
        self.assertEqual(control_win.get_volume(), before)


@unittest.skipUnless(WIN, "drives a real Notepad on Windows")
class NotepadRoundTrip(unittest.TestCase):
    """Launch -> identify window + process -> focus (verified) -> type -> save -> read the file back -> close -> process gone."""

    def setUp(self):
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.dir = tempfile.mkdtemp(prefix="pakman accept ")           # a space in the path on purpose
        self.name = f"pakman-acceptance-{os.getpid()}.txt"
        self.path = os.path.join(self.dir, self.name)
        open(self.path, "w").close()
        self.pid = 0

    def tearDown(self):
        if self.pid:                                                    # never leave a Notepad (or its Save dialog) behind
            subprocess.run(["taskkill", "/PID", str(self.pid), "/F"], capture_output=True)
        shutil.rmtree(self.dir, True)

    def _window(self):
        return next((h for h, t in self.d._windows() if self.name.lower() in t.lower()), 0)

    def _pid(self, hwnd):
        import ctypes
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def _alive(self, pid):
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True).stdout
        return f'"{pid}"' in out

    def test_launch_type_save_verify_close(self):
        msg = self.d.open_app("notepad", self.path)
        self.assertIn("launched", msg)
        hwnd = wait_for(self._window, 20)
        self.assertTrue(hwnd, f"no Notepad window titled {self.name}; windows: {[t for _h, t in self.d._windows()][:15]}")
        self.pid = self._pid(hwnd)
        self.assertEqual(self.d._proc_name(hwnd), "notepad.exe")

        self.assertIn("checked", self.d.focus(self.name, wait=5))
        self.assertEqual(self.d.foreground(), int(hwnd))

        # UI Automation reads the real window in front: Notepad's own menu, grounded (not guessed from pixels)
        from pacman_ai.winapp import uia
        nodes = uia.nodes(seconds=20, hwnd=int(hwnd))
        stolen = []
        for _ in range(2):            # another window (e.g. a console that a background process opened) may take focus in between:
            fg = self.d.foreground()  # record which one, bring Notepad back and read again; the File-menu check itself is unchanged
            if any(n["role"] == "menu item" and n["name"] == "File" for n in nodes):   # read by window handle: focus not required
                break
            if fg != int(hwnd):
                stolen.append(f"{fg}:{self.d._proc_name(fg)}")
            self.d.focus(self.name, wait=5)
            nodes = uia.nodes(seconds=20, hwnd=int(hwnd))
        if stolen:
            print(f"\nNOTE: focus was taken from Notepad by {stolen} during the UIA read")
        self.assertTrue(any(n["role"] == "menu item" and n["name"] == "File" for n in nodes),
                        f"UIA didn't see Notepad's File menu: {[(n['role'], n['name']) for n in nodes][:20]}; why: {uia.last_error!r}; "
                        f"foreground={self.d.foreground()} notepad={int(hwnd)}; raw tree:\n{uia.debug_tree()}")
        self.assertTrue(any(self.name.lower() in n["app"].lower() for n in nodes))
        # Native Win32 menu bars are represented too, and can be invoked by exact label.
        from pacman_ai.winapp import uia
        self.assertIn("opened native menu", uia.invoke("File", "menu item"))
        self.d.press_key("esc")
        # Closing a native menu can briefly leave the menu loop active even after
        # Escape; re-establish focus before sending the first Unicode key event.
        self.assertIn("checked", self.d.focus(self.name, wait=5))
        time.sleep(0.25)

        text = "Pakman acceptance ✓ Größe 😀\nsecond line 12345"
        self.assertIn("typed", self.d.type_text(text, delay_ms=5))
        self.d.press_key("ctrl+s")

        def saved():
            try:
                with open(self.path, encoding="utf-8-sig") as f:
                    return f.read().replace("\r\n", "\n") == text
            except OSError:
                return False
        self.assertTrue(wait_for(saved, 10), f"file contents after save: {open(self.path, 'rb').read()[:200]!r}")
        digest = hashlib.sha256(text.replace("\n", "\r\n").encode("utf-8")).hexdigest()
        with open(self.path, "rb") as f:
            raw = f.read()
        self.assertEqual(hashlib.sha256(raw.removeprefix(b"\xef\xbb\xbf")).hexdigest(), digest)

        self.d.close(self.name)
        closed = wait_for(lambda: not self._window(), 10)
        if closed:
            # Newer Notepad versions may persist unsaved sessions and close without a prompt.
            # Verify Pakman's observation matches what Windows actually did.
            self.assertTrue(wait_for(lambda: not self._alive(self.pid), 10), "Notepad window closed but its process is still running")
        else:
            # Older Notepad versions keep the window open while asking what to do with unsaved work.
            self.assertTrue(self._window(), "Notepad neither closed nor remained visible")
            self.assertTrue(self._alive(self.pid), "Notepad disappeared while the window lookup still reports it")
        if closed:
            self.pid = 0

    def test_arrange_reads_the_window_back_and_close_is_honest(self):
        from pacman_ai.winapp import control_win as cw
        self.d.open_app("notepad", self.path)
        hwnd = wait_for(self._window, 20)
        self.assertTrue(hwnd)
        self.pid = self._pid(hwnd)
        self.assertEqual(cw.window("maximize", self.name), f"Made {self.name} full size.")
        self.assertEqual(cw.window("restore", self.name), f"Restored {self.name}.")
        self.assertEqual(cw.window("left", self.name), f"Put {self.name} on the left.")
        self.assertIn("checked", self.d.focus(self.name, wait=5))
        time.sleep(0.2)
        self.d.type_text("unsaved", delay_ms=5)
        out = cw.window("close", self.name)
        if self._window():
            # Older Notepad builds keep the window open on an unsaved-changes prompt.
            self.assertIn("still open", out)
            self.assertTrue(self._alive(self.pid))
        else:
            # Newer Notepad builds may persist the edit/session and close immediately.
            self.assertTrue(out.startswith("Closed "), out)
            self.assertTrue(wait_for(lambda: not self._alive(self.pid), 10))
            self.pid = 0

    def test_emergency_stop_halts_typing_midway(self):
        open(self.path, "w").close()
        self.d.open_app("notepad", self.path)
        hwnd = wait_for(self._window, 20)
        self.assertTrue(hwnd)
        self.pid = self._pid(hwnd)
        self.d.focus(self.name, wait=5)
        typed = {"n": 0}
        old = self.d.SHOULD_STOP
        def stop_after_five():
            typed["n"] += 1
            return typed["n"] > 5
        self.d.SHOULD_STOP = stop_after_five
        try:
            with self.assertRaisesRegex(RuntimeError, "Emergency Stop: typing stopped after 5 of"):
                self.d.type_text("abcdefghijklmnop", delay_ms=0)
        finally:
            self.d.SHOULD_STOP = old

    def test_focus_on_a_missing_window_fails_honestly(self):
        with self.assertRaises(RuntimeError):
            self.d.focus(f"no-such-window-{os.getpid()}-xyz")


@unittest.skipUnless(WIN, "captures the real Windows desktop")
class RealScreenshot(unittest.TestCase):
    def test_png_of_the_whole_desktop_into_a_folder_with_spaces(self):
        import ctypes
        import struct
        from pacman_ai.winapp import desktop_win as d
        dd = tempfile.mkdtemp(prefix="Jo Smith ")                           # a profile name with a space used to break this
        self.addCleanup(shutil.rmtree, dd, True)
        out = os.path.join(dd, "shot $(whoami).png")                          # and must never be run as PowerShell
        self.assertEqual(d.screenshot(out), out)
        with open(out, "rb") as f:
            head = f.read(24)
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", head[16:24])
        u = ctypes.windll.user32
        u.SetProcessDPIAware()
        self.assertEqual((w, h), (u.GetSystemMetrics(78), u.GetSystemMetrics(79)))   # SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN, full size


@unittest.skipUnless(WIN, "uses the real Windows clipboard (and puts the old text back)")
class RealClipboard(unittest.TestCase):
    def test_round_trip_with_accents_emoji_and_lines(self):
        from pacman_ai.winapp import desktop_win as d
        try:
            before = d.clipboard_get()
        except RuntimeError:
            before = None
        text = "Pakman clipboard ✓ Größe 😀\nline two"
        try:
            self.assertIn("(checked)", d.clipboard_set(text))
            self.assertEqual(d.clipboard_get().replace("\r\n", "\n"), text)
        finally:
            if before:
                d.clipboard_set(before)


@unittest.skipUnless(WIN, "runs real PowerShell")
class StructuredPowerShell(unittest.TestCase):
    def test_hostile_arguments_are_data_not_code(self):
        from pacman_ai.winapp import winps
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        canary = os.path.join(d, "pwned.txt")
        hostile = (f"\"; New-Item -ItemType File -Path '{canary}'; \"' ; $(New-Item -ItemType File -Path '{canary}') "
                   f"`; & {{ New-Item -ItemType File -Path '{canary}' }} | Out-Null # ' \u2018 \u201c")
        got = winps.run_json("@{ echo = [string]$A.s; n = ([string]$A.s).Length } | ConvertTo-Json -Compress", {"s": hostile})
        self.assertEqual(got["echo"], hostile)
        self.assertEqual(got["n"], len(hostile))
        self.assertFalse(os.path.exists(canary), "a hostile argument was executed as PowerShell code")

    def test_errors_come_back_as_errors(self):
        from pacman_ai.winapp import winps
        with self.assertRaises(RuntimeError) as cm:
            winps.run_json("Get-Item -LiteralPath 'Z:\\definitely\\not\\here-pakman'")
        self.assertTrue(str(cm.exception))

    def test_timeout_is_enforced(self):
        from pacman_ai.winapp import winps
        t = time.time()
        with self.assertRaises(RuntimeError):
            winps.run_json("Start-Sleep -Seconds 30; '{}'", timeout=3)
        self.assertLess(time.time() - t, 15)


if __name__ == "__main__":
    unittest.main()

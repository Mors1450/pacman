"""app.close_all on real Windows: two Notepad windows this test opens are closed and checked gone; one with unsaved
text either closes (newer Notepad keeps the text itself) or its 'save changes?' prompt is read back - never answered.
Only Notepads started here are counted. CI-Windows evidence; skipped elsewhere."""
import ctypes
import os
import subprocess
import tempfile
import time
import unittest

from base import PMCase


def wait_for(fn, seconds=15.0, step=0.25):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealCloseAll(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.before = {h for h, _t in self.d._windows() if "notepad" in self.d._proc_name(h)}
        self.dir = tempfile.mkdtemp(prefix="pm-close-")
        self.procs = []

    def tearDown(self):
        for h, _t in self.d._windows():
            if h not in self.before and "notepad" in self.d._proc_name(h):
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
        super().tearDown()

    def mine(self):
        return [h for h, _t in self.d._windows() if h not in self.before and "notepad" in self.d._proc_name(h)]

    def open_two(self):
        for i in (1, 2):
            f = os.path.join(self.dir, f"close{i}.txt")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(f"file {i}")
            subprocess.Popen(["notepad.exe", f])
        self.assertTrue(wait_for(lambda: len(self.mine()) >= 2, 20), "two Notepad windows never appeared")

    def test_closes_and_checks(self):
        self.open_two()                                   # (any Notepad left by an earlier test on the runner closes too)
        from pacman_ai.winapp import closeapp
        app = self.make_app()
        r = closeapp.close_all("notepad", cfg=app.cfg)
        self.assertGreaterEqual(r["asked"], 2, r)
        self.assertEqual(r["closed"], r["asked"], r)
        self.assertEqual(self.mine(), [])
        print(f"\nREAL CLOSE ALL: {closeapp.describe('notepad', r)}")

    def test_a_live_notepad_is_responding(self):
        self.open_two()
        from pacman_ai.winapp import closeapp
        out = closeapp.responding("notepad")
        print("\nREAL RESPONDING: " + out)
        self.assertIn("is responding", out)

    def test_unsaved_text_is_reported_not_discarded(self):
        subprocess.Popen(["notepad.exe"])
        h = wait_for(lambda: (self.mine() or [0])[0], 20)
        self.assertTrue(h)
        self.d.focus_hwnd(h)
        time.sleep(0.8)
        self.d.type_text("unsaved Pakman text")
        from pacman_ai.winapp import closeapp
        r = closeapp.close_all("notepad", wait=4, cfg=self.make_app().cfg)
        out = closeapp.describe("notepad", r)
        if not self.mine():
            print(f"\nREAL CLOSE ALL (unsaved): this Notepad closed without asking (it keeps unsaved text itself): {out}")
            return
        self.assertTrue(r["still_open"], r)
        self.assertTrue(self.mine(), "the window vanished although close_all said it is still open")
        self.assertTrue(r["prompts"], f"no prompt was read back: {r}")
        self.assertIn("is asking", out)
        print(f"\nREAL CLOSE ALL (unsaved): {out}")


if __name__ == "__main__":
    unittest.main()

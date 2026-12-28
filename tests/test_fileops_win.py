"""Opening a file by path and showing it in Explorer on real Windows (CI-Windows evidence; skipped elsewhere)."""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import unittest


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealOpenAndReveal(unittest.TestCase):
    def setUp(self):
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.before = {h for h, _t in self.d._windows()}
        self.dir = tempfile.mkdtemp(prefix="pm-fileops-")
        self.path = os.path.join(self.dir, f"pakman-open-{os.getpid()}.txt")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("opened by Pakman")

    def tearDown(self):
        for h, _t in self.d._windows():
            if h in self.before:
                continue
            name = self.d._proc_name(h)
            if "notepad" in name:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
            elif "explorer" in name:
                ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)
        time.sleep(1)
        shutil.rmtree(self.dir, True)

    def test_open_shows_a_window_and_reveal_opens_its_folder(self):
        from pacman_ai.computer import fileops
        out = fileops.open_file(self.path, wait=15)
        print("\nREAL OPEN: " + out.encode("ascii", "replace").decode())
        self.assertIn("it's on screen", out)
        out = fileops.reveal(self.path, wait=15)
        print("REAL REVEAL: " + out.encode("ascii", "replace").decode())
        self.assertIn("Explorer is showing it", out)


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealRecycleBin(RealOpenAndReveal):
    test_open_shows_a_window_and_reveal_opens_its_folder = None

    def test_recycle_bin_opens_in_explorer(self):
        from pacman_ai.computer import desk
        desk.open_path("recycle bin")
        end, new = time.time() + 15, []
        while time.time() < end and not new:
            new = [t for h, t in self.d._windows() if h not in self.before and "explorer" in self.d._proc_name(h)]
            time.sleep(0.3)
        print("REAL RECYCLE BIN window: " + repr(new[:1]).encode("ascii", "replace").decode())
        self.assertTrue(new, "no Explorer window opened for the Recycle Bin")


if __name__ == "__main__":
    unittest.main()

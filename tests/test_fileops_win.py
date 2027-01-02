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
        out = fileops.reveal(os.path.dirname(self.path), wait=15)          # a folder: opened in Explorer
        print("REAL REVEAL FOLDER: " + out.encode("ascii", "replace").decode())
        self.assertIn("Opened the folder", out)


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


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealFindAndOpen(RealOpenAndReveal):
    """'find my <words> and open it': a real file in the real Documents folder found by words in its name and opened."""
    test_open_shows_a_window_and_reveal_opens_its_folder = None

    def test_find_by_words_and_open(self):
        from pacman_ai import paths
        from pacman_ai.computer import fileops
        tag = f"pmfind{os.getpid()}"
        f = paths.known_folder("documents") / f"Quarterly {tag} Report.txt"
        f.write_text("found and opened by Pakman", encoding="utf-8")
        try:
            out = fileops.find_and_open(f"{tag} report")
            print("\nREAL FIND+OPEN: " + out.encode("ascii", "replace").decode())
            self.assertIn("it's on screen", out)
        finally:
            for h, _t in self.d._windows():                       # the Notepad showing it, before the file goes
                if h not in self.before and "notepad" in self.d._proc_name(h):
                    pid = ctypes.c_ulong()
                    ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
            time.sleep(1)
            f.unlink(missing_ok=True)

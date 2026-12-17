"""Save As / Open dialogs (blueprint 108): every outcome is reported honestly; a 'replace?' question is never answered for you.
On Windows CI a real Notepad Save As dialog is filled and the file is checked on disk."""
import os
import subprocess
import tempfile
import time
import unittest

from pacman_ai.winapp import filedialog as F


class Explain(unittest.TestCase):
    P = r"C:\Users\me\Documents\notes.txt"

    def test_not_a_dialog(self):
        self.assertIn("isn't a Save/Open dialog", F.explain({"cls": "Notepad", "title": "Untitled"}, self.P, "save", None, None))

    def test_followup_question_is_left_to_you(self):
        out = F.explain({"cls": "#32770", "found": True, "typed": self.P, "followup": "Confirm Save As",
                         "followup_text": "notes.txt already exists. Do you want to replace it?"}, self.P, "save", None, None)
        self.assertIn("I stopped there", out)
        self.assertIn("already exists", out)

    def test_saved_is_checked_on_disk(self):
        r = {"cls": "#32770", "found": True, "typed": self.P, "closed": True, "button": "Save"}
        self.assertIn("checked on disk", F.explain(r, self.P, "save", None, lambda: (True, 5.0, 12)))
        self.assertIn("was not created", F.explain(r, self.P, "save", None, lambda: (False, 0.0, 0)))
        self.assertIn("did not change", F.explain(r, self.P, "save", (True, 5.0, 12), lambda: (True, 5.0, 12)))

    def test_paths(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(F.check_path(os.path.join(d, "a.txt"), "save"), os.path.join(d, "a.txt"))
            with self.assertRaises(ValueError):
                F.check_path(os.path.join(d, "missing", "a.txt"), "save")
            with self.assertRaises(ValueError):
                F.check_path(os.path.join(d, "a.txt"), "open")


@unittest.skipUnless(os.name == "nt", "fills a real Notepad Save As dialog")
class RealSaveAs(unittest.TestCase):
    def test_notepad_save_as(self):
        import ctypes
        import shutil
        from pacman_ai.winapp import desktop_win as d
        tmp = tempfile.mkdtemp(prefix="pakman dialog ")
        self.addCleanup(shutil.rmtree, tmp, True)
        name = f"pakman-dialog-src-{os.getpid()}.txt"
        src, target = os.path.join(tmp, name), os.path.join(tmp, f"pakman dialog saved {os.getpid()}.txt")
        with open(src, "w", encoding="utf-8") as f:
            f.write("dialog test")
        d.open_app("notepad", src)
        hwnd, end = 0, time.time() + 20
        while time.time() < end and not hwnd:
            hwnd = next((h for h, t in d._windows() if name.lower() in t.lower()), 0)
            time.sleep(0.2)
        self.assertTrue(hwnd, "Notepad didn't open")
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        self.addCleanup(subprocess.run, ["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
        def dialog_in_front():
            buf = ctypes.create_unicode_buffer(64)
            ctypes.windll.user32.GetClassNameW(ctypes.windll.user32.GetForegroundWindow(), buf, 64)
            return buf.value == "#32770"
        opened = False
        for _attempt in range(3):                                                # a just-opened Notepad can miss the first shortcut
            self.assertIn("checked", d.focus(name, wait=5))
            time.sleep(1.0)
            d.press_key("ctrl+shift+s")                                          # Save As
            end = time.time() + 6
            while time.time() < end and not dialog_in_front():
                time.sleep(0.2)
            if dialog_in_front():
                opened = True
                break
        self.assertTrue(opened, "Notepad's Save As dialog didn't open")
        out = F.fill(target, "save")
        self.assertIn("checked on disk", out)
        with open(target, encoding="utf-8-sig") as f:
            self.assertEqual(f.read(), "dialog test")


if __name__ == "__main__":
    unittest.main()

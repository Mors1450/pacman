"""Windows error boxes explained (blueprint 78/405): known errors get a meaning and a fix, unknown ones an honest answer,
buttons are listed but never pressed; error.explain also understands pasted Windows errors. Real dialog read on Windows CI."""
import os
import subprocess
import time
import unittest

from pacman_ai.core import friendly
from pacman_ai.winapp import errordialog as E


class Known(unittest.TestCase):
    def test_missing_vc_runtime(self):
        out = E.describe({"title": "game.exe - System Error", "texts": [
            "The code execution cannot proceed because MSVCP140.dll was not found. Reinstalling the program may fix this problem."],
            "buttons": ["OK", "Close"]})
        self.assertIn("Visual C++ runtime", out)
        self.assertIn("Microsoft.VCRedist", out)
        self.assertIn("Its buttons: OK. I won't press them", out)

    def test_each_family(self):
        for text, word in (("The file is being used by another process", "Another program"),
                           ("There is not enough space on the disk", "drive is full"),
                           ("Access is denied.", "permissions"),
                           ("You must install or update .NET to run this application.", ".NET"),
                           ("The application was unable to start correctly (0xc000007b).", "32-bit"),
                           ("Windows protected your PC", "SmartScreen")):
            self.assertIn(word, E.describe({"title": "Error", "texts": [text]}), text)

    def test_unknown_is_honest(self):
        self.assertIn("I don't recognise this exact error", E.describe({"title": "Widget", "texts": ["Flux capacitor misaligned"]}))
        self.assertIn("can't read the window", E.describe({}))

    def test_pasted_text_through_error_explain(self):
        self.assertIn("Visual C++", friendly.explain("VCRUNTIME140_1.dll was not found").text())
        self.assertIn("psutil", friendly.explain("ModuleNotFoundError: No module named 'psutil'").text())   # Pakman's own errors first


@unittest.skipUnless(os.name == "nt", "reads a real Windows message box")
class RealDialog(unittest.TestCase):
    def test_reads_a_real_message_box(self):
        title = f"Pakman test {os.getpid()}"
        ps = ("Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.MessageBox]::Show("
              "'The code execution cannot proceed because MSVCP140.dll was not found.', '" + title + "')")
        proc = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-Command", ps])
        self.addCleanup(proc.kill)
        from pacman_ai.winapp import desktop_win as d
        out, end = "", time.time() + 25
        while time.time() < end:
            time.sleep(0.5)
            if not any(title in t for _h, t in d._windows()):
                continue
            try:
                d.focus(title, wait=3)                         # a box opened by a background process may not be in front yet
            except Exception:  # noqa: BLE001
                pass
            out = E.read_front()
            if "MSVCP140" in out:
                break
        self.assertIn("Visual C++ runtime", out)
        self.assertEqual(proc.poll(), None)                       # still open: Pakman pressed nothing


if __name__ == "__main__":
    unittest.main()

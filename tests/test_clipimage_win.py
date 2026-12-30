"""A real screenshot on the real Windows clipboard (CI-Windows; skipped elsewhere)."""
import os
import subprocess
import unittest

from base import PMCase


@unittest.skipUnless(os.name == "nt", "real Windows")
class RealScreenshotToClipboard(PMCase):
    def test_screenshot_lands_on_the_clipboard(self):
        out = self.make_app().registry.get("screen.capture").fn(copy="true")
        print("\nREAL SCREENSHOT -> CLIPBOARD: " + out.encode("ascii", "replace").decode())
        self.assertIn("picture is on it", out)
        r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command",
                            "Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Clipboard]::ContainsImage()"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout.strip(), "True")                         # read independently of Pakman


if __name__ == "__main__":
    unittest.main()

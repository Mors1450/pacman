"""screen.find_text on a real Edge page (UI Automation text, CI-Windows evidence; skipped elsewhere)."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from test_mouse_drag_scroll_win import _edge, wait_for


@unittest.skipUnless(os.name == "nt" and _edge(), "a real Edge window on Windows")
class RealFind(unittest.TestCase):
    def test_counts_words_on_a_real_page(self):
        from pacman_ai.winapp import desktop_win as d
        from pacman_ai.winapp import findtext
        prof = tempfile.mkdtemp(prefix="pm-edge-find-")
        page = Path(prof) / "find.html"
        page.write_text("<!doctype html><title>PM find probe</title><p>Pakman zebra one.</p><p>Another zebra here.</p>"
                        "<button>Zebra button</button><button>Submit</button>", encoding="utf-8")
        p = subprocess.Popen([_edge(), f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check", "--new-window",
                              page.as_uri()])
        try:
            hwnd = wait_for(lambda: next((h for h, t in d._windows() if "PM find probe" in t), 0), 60)
            self.assertTrue(hwnd)
            d.focus_hwnd(hwnd)
            r = wait_for(lambda: (lambda x: x if x["matches"] >= 3 else None)(findtext.find("zebra", hwnd)), 30, 1)
            self.assertIsNotNone(r, "UIA never showed the page's text")
            self.assertEqual(r["matches"], 3)
            self.assertEqual(findtext.find("submit button", hwnd)["matches"], 1)
            self.assertEqual(findtext.find("giraffe", hwnd)["matches"], 0)
            print("\nREAL FIND TEXT: " + findtext.describe(r).encode("ascii", "replace").decode())
        finally:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            time.sleep(1)
            shutil.rmtree(prof, True)


if __name__ == "__main__":
    unittest.main()

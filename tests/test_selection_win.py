"""'this' = what you've selected, read from the app itself through UI Automation (never the clipboard) - on real Windows
(CI-Windows evidence; skipped elsewhere). A real Edge page selects a sentence when it loads; Pakman reads that selection, then
'copy this into notepad' puts it into a real Notepad, checked through Notepad's own text box. The clipboard must be unchanged."""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from base import PMCase
from test_mouse_drag_scroll_win import _edge, wait_for

PHRASE = f"Selected sentence {os.getpid()} for Pakman"


@unittest.skipUnless(os.name == "nt" and _edge(), "real Windows with Edge")
class RealSelection(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win as d
        self.d = d
        self.before = {h for h, _t in d._windows()}
        self.prof = tempfile.mkdtemp(prefix="pm-sel-")
        page = Path(self.prof) / "sel.html"
        page.write_text("<!doctype html><title>PM selection page</title><p>Not this line.</p>"
                        f"<p id='s'>{PHRASE}</p><p>Nor this one.</p>"
                        "<script>window.onload=function(){var r=document.createRange();r.selectNodeContents(document.getElementById('s'));"
                        "var s=window.getSelection();s.removeAllRanges();s.addRange(r);}</script>", encoding="utf-8")
        self.edge = subprocess.Popen([_edge(), f"--user-data-dir={self.prof}", "--no-first-run", "--no-default-browser-check",
                                      "--new-window", page.as_uri()])
        self.assertTrue(wait_for(lambda: any("PM selection page" in t for _h, t in d._windows()), 60), "Edge page never appeared")
        self.app = self.make_app()

    def tearDown(self):
        for h, _t in self.d._windows():
            if h not in self.before and "notepad" in self.d._proc_name(h):
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
        subprocess.run(["taskkill", "/PID", str(self.edge.pid), "/T", "/F"], capture_output=True)
        time.sleep(1)
        shutil.rmtree(self.prof, True)
        super().tearDown()

    def test_read_the_selection_then_copy_this_into_notepad(self):
        from pacman_ai.core import offline
        from pacman_ai.winapp import selection, uia
        h = next(h for h, t in self.d._windows() if "PM selection page" in t)
        self.d.focus_hwnd(h, "PM selection page", wait=5)
        self.d.clipboard_set("clipboard before the test")
        got = wait_for(lambda: selection.read(h)["text"].strip(), 30, 1)
        print(f"\nREAL SELECTION from Edge: {got!r}")
        self.assertEqual(got, PHRASE)                                                   # just the selected line
        self.assertEqual(self.app.registry.get("screen.selection").fn(), PHRASE)         # the window in front: this page
        it = offline.intent("copy this into notepad")
        self.assertEqual(it["args"], {"source": "selection", "what": "", "dest": "window:notepad"})
        out = self.app.registry.get("xfer.copy").fn(**it["args"])
        print("REAL XFER selection -> Notepad: " + out.encode("ascii", "replace").decode())
        self.assertIn("Checked:", out)
        np = next(hh for hh, _t in self.d._windows() if hh not in self.before and "notepad" in self.d._proc_name(hh))
        vals = [str(e.get("value") or "") for e in uia.elements(np, 400)["elements"] if e.get("type") in ("Edit", "Document")]
        self.assertTrue(any(PHRASE in v for v in vals), vals[:3])                       # independently, from Notepad itself
        self.assertEqual(self.d.clipboard_get(), "clipboard before the test")            # the clipboard is left as it was


if __name__ == "__main__":
    unittest.main()

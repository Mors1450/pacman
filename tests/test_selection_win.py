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

PHRASE = f"Selected sentence {os.getpid()} for Pakman \u2013 caf\u00e9 na\u00efve \u6771\u4eac"   # non-ASCII: it came back garbled


@unittest.skipUnless(os.name == "nt" and _edge(), "real Windows with Edge")
class RealSelection(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win as d
        self.d = d
        self.before = {h for h, _t in d._windows()}
        self.prof = tempfile.mkdtemp(prefix="pm-sel-")
        page = Path(self.prof) / "sel.html"
        page.write_text("<!doctype html><meta charset=\"utf-8\"><title>PM selection page</title><p>Not this line.</p>"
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
        print(f"\nREAL SELECTION from Edge: {ascii(got)}")   # the CI console is cp1252: repr() of Japanese crashed print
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
        from pacman_ai.winapp import findtext
        page = findtext.page_text(hwnd=h)
        print("REAL PAGE TEXT: " + page["text"][:200].encode("ascii", "replace").decode())
        self.assertIn(PHRASE, page["text"])                                              # 'read this page': its own text
        self.assertIn("Not this line.", page["text"])
        self.assertNotIn("Address and search bar", page["text"])                      # the page, not Edge's own toolbar


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.name == "nt" and _edge(), "real Windows with Edge")
class RealBehindPakman(PMCase):
    """Typed into Pakman's window, 'type X' / 'press ctrl+...' go to YOUR window behind it, never into Pakman's own Edge app
    window (a window titled 'Pakman' in another process). Real Notepad, real Edge --app window (CI-Windows)."""
    def test_keys_go_to_the_window_behind_pakman(self):
        from pacman_ai.core import observe
        from pacman_ai.winapp import desktop_win as d, uia
        before = {h for h, _t in d._windows()}
        prof = tempfile.mkdtemp(prefix="pm-behind-")
        page = Path(prof) / "p.html"
        page.write_text("<!doctype html><title>Pakman</title><textarea autofocus id='chat'></textarea>", encoding="utf-8")
        np = subprocess.Popen(["notepad.exe"])
        edge = None
        try:
            self.assertTrue(wait_for(lambda: [h for h, _t in d._windows() if h not in before and "notepad" in d._proc_name(h)], 20))
            note = next(h for h, _t in d._windows() if h not in before and "notepad" in d._proc_name(h))
            d.focus_hwnd(note, "Notepad", wait=5)
            edge = subprocess.Popen([_edge(), f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check",
                                     f"--app={page.as_uri()}"])
            pak = wait_for(lambda: next((h for h, t in d._windows() if t.strip() == "Pakman" and h not in before), 0), 60)
            self.assertTrue(pak, "the stand-in Pakman window never appeared")
            d.focus_hwnd(pak, "Pakman", wait=5)
            self.assertTrue(observe.is_pakman_app_window(observe.foreground_hwnd()))
            self.assertEqual(observe.user_window(), note)                                # the window behind Pakman
            app = self.make_app()
            word = f"behind pakman {os.getpid()}"
            out = app.registry.get("app.type").fn(text=word)
            print("REAL BEHIND PAKMAN: " + out.encode("ascii", "replace").decode())
            vals = lambda: [str(e.get("value") or "") for e in uia.elements(note, 400)["elements"]   # noqa: E731
                            if e.get("type") in ("Edit", "Document")]
            self.assertTrue(wait_for(lambda: any(word in v for v in vals()), 10), vals()[:3])   # in Notepad, read from Notepad
        finally:
            for p in (edge, np):
                if p:
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            for h, _t in d._windows():
                if h not in before and "notepad" in d._proc_name(h):
                    pid = ctypes.c_ulong()
                    ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
            time.sleep(1)
            shutil.rmtree(prof, True)

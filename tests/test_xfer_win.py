"""Cross-app transfer on real Windows (CI-Windows evidence; skipped elsewhere): the order number shown on a real Edge page
goes into a real Notepad (read back from Notepad's own text box through UI Automation) and into a file (read back)."""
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

ORDER = f"ORD-{os.getpid()}-7731"


@unittest.skipUnless(os.name == "nt" and _edge(), "real Windows with Edge")
class RealTransfer(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win as d
        self.d = d
        self.before = {h for h, _t in d._windows()}
        self.prof = tempfile.mkdtemp(prefix="pm-xfer-")
        page = Path(self.prof) / "order.html"
        page.write_text(f"<!doctype html><title>PM order page</title><h1>Your order</h1><p>Order number: {ORDER}</p>"
                        "<p>Total: $41.50</p>", encoding="utf-8")
        self.edge = subprocess.Popen([_edge(), f"--user-data-dir={self.prof}", "--no-first-run", "--no-default-browser-check",
                                      "--new-window", page.as_uri()])
        self.assertTrue(wait_for(lambda: any("PM order page" in t for _h, t in d._windows()), 60), "Edge page never appeared")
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

    def test_page_value_into_notepad_and_a_file(self):
        from pacman_ai.winapp import uia
        xfer = self.app.registry.get("xfer.copy").fn
        h = next(h for h, t in self.d._windows() if "PM order page" in t)
        wait_for(lambda: any(ORDER in str(e.get("name") or "") for e in uia.elements(h, 800).get("elements", [])), 30, 1)
        subprocess.Popen(["notepad.exe"])
        np = wait_for(lambda: next((hh for hh, t in self.d._windows() if hh not in self.before and "notepad" in self.d._proc_name(hh)), 0), 20)
        self.assertTrue(np)
        title = next(t for hh, t in self.d._windows() if hh == np)
        out = xfer(source="window:PM order page", what="order number", dest="window:" + title.split(" - ")[0])
        print("\nREAL XFER page -> Notepad: " + out.encode("ascii", "replace").decode())
        self.assertIn(f"'{ORDER}'", out)
        self.assertIn("Checked:", out)
        vals = [str(e.get("value") or "") for e in uia.elements(np, 400)["elements"] if e.get("type") in ("Edit", "Document")]
        self.assertTrue(any(ORDER in v for v in vals), vals[:3])                          # independently, from Notepad itself
        f = Path(self.prof) / "orders.txt"
        out = xfer(source="window:PM order page", what="total", dest=f"file:{f}")
        print("REAL XFER page -> file: " + out.encode("ascii", "replace").decode())
        self.assertEqual(f.read_text(encoding="utf-8").strip(), "$41.50")


if __name__ == "__main__":
    unittest.main()

"""Blueprint 111 (P0): typing STOPS when another window unexpectedly comes to the front - nothing is typed into the wrong
window, and the step reports how far it got. Real Windows (CI-Windows; skipped elsewhere): Pakman types a long text into a real
Notepad; part-way through, a second real window (a small Tk text box in another process) is brought to the front."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from base import PMCase

TK = r'''
import sys, tkinter as tk
out = sys.argv[1]
r = tk.Tk(); r.title("PM steal target"); t = tk.Text(r); t.pack()
def done():
    open(out, "w", encoding="utf-8").write(t.get("1.0", "end-1c")); r.destroy()
r.after(int(sys.argv[2]), done); r.mainloop()
'''


def wait_for(fn, secs=20, step=0.25):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealFocusSteal(PMCase):
    def test_typing_stops_when_another_window_comes_forward(self):
        from pacman_ai.winapp import desktop_win as d, uia
        before = {h for h, _t in d._windows()}
        tmp = Path(tempfile.mkdtemp(prefix="pm-steal-"))
        script, out = tmp / "tk_target.py", tmp / "target.txt"
        script.write_text(TK, encoding="utf-8")
        np = subprocess.Popen(["notepad.exe"])
        tkp = subprocess.Popen([sys.executable, str(script), str(out), "20000"])
        try:
            note = wait_for(lambda: next((h for h, _t in d._windows() if h not in before and "notepad" in d._proc_name(h)), 0))
            other = wait_for(lambda: next((h for h, t in d._windows() if t == "PM steal target"), 0))
            self.assertTrue(note and other, "the two windows never appeared")
            app = self.make_app()
            text = "x" * 400                                          # ~6 s at 15 ms a key: plenty of time to be interrupted
            d.focus_hwnd(note, "Notepad", wait=5)
            threading.Timer(1.5, lambda: d.focus_hwnd(other, "PM steal target", wait=5)).start()
            t0 = time.time()
            with self.assertRaises(RuntimeError) as e:
                app.registry.get("app.type").fn(text=text, window=str(note))
            msg = str(e.exception)
            print(f"\nREAL FOCUS STEAL ({time.time() - t0:.1f}s): {msg}")
            self.assertIn("a different window came to the front", msg)
            typed = "".join(str(x.get("value") or "") for x in uia.elements(note, 300)["elements"] if x.get("type") in ("Edit", "Document"))
            self.assertLess(typed.count("x"), len(text))                  # it stopped part-way...
            self.assertGreater(typed.count("x"), 0)                       # ...after really typing into Notepad
            tkp.wait(timeout=40)
            leaked = out.read_text(encoding="utf-8") if out.exists() else ""
            print(f"Notepad got {typed.count('x')} characters; the window that came forward got {len(leaked)}")
            self.assertLessEqual(len(leaked), 1)                          # at most the key already in flight - never the rest
        finally:
            for p in (np, tkp):
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
            for h, _t in d._windows():
                if h not in before and "notepad" in d._proc_name(h):
                    import ctypes
                    pid = ctypes.c_ulong()
                    ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)


if __name__ == "__main__":
    unittest.main()

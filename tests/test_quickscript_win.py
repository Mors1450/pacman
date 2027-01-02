"""CI-Windows: a script Pakman wrote (model MOCKED - no model on this job) is saved, opened in the REAL Notepad, its window is
seen, Notepad shows the code, and 'run it' starts it with the real Python and it finishes. Skipped elsewhere."""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock


@unittest.skipUnless(os.name == "nt", "real Windows desktop")
class RealNotepadScript(unittest.TestCase):
    def setUp(self):
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.before = {h for h, _t in self.d._windows()}
        self.dir = tempfile.mkdtemp(prefix="pm-quickscript-")

    def tearDown(self):
        for h, _t in self.d._windows():
            if h not in self.before and "notepad" in self.d._proc_name(h):
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
        time.sleep(1)
        shutil.rmtree(self.dir, True)

    def test_write_open_in_notepad_and_run(self):
        from pacman_ai.dev import quickscript as Q
        from pacman_ai.winapp import uia
        marker = f"pakman-script-{os.getpid()}"
        reply = f"```python\nimport pathlib\nprint('{marker}')\npathlib.Path(r'{self.dir}', 'ran.txt').write_text('{marker}')\n```"
        router = mock.Mock(complete=lambda *a, **k: mock.Mock(text=reply, backend="mock"))
        out = Q.write_script(router, "make me a tiny marker script in python in notepad", "notepad", folder=self.dir, wait=15)
        print("\nREAL QUICK SCRIPT: " + out.encode("ascii", "replace").decode())
        self.assertIn("opened it in Notepad", out)
        h = next(h for h, t in self.d._windows() if h not in self.before and "notepad" in self.d._proc_name(h))
        text = ""
        for _ in range(20):                                          # what Notepad is really showing
            els = uia.elements(h, 200).get("elements", [])
            text = " ".join(str(e.get("value") or e.get("name") or "") for e in els)
            if marker in text:
                break
            time.sleep(0.5)
        self.assertIn(marker, text, "Notepad doesn't show the script")
        out = Q.run_script(folder=self.dir)
        print("REAL RUN SCRIPT: " + out.encode("ascii", "replace").decode())
        ran, got = os.path.join(self.dir, "ran.txt"), ""
        for _ in range(40):                                          # the file can exist a moment before its text is written
            try:
                with open(ran, encoding="utf-8") as f:
                    got = f.read()
            except OSError:
                got = ""
            if got == marker:
                break
            time.sleep(0.5)
        self.assertEqual(got, marker)

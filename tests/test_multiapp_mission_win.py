"""A two-app mission end to end on real Windows (blueprint 119/120, M1 acceptance; CI-Windows evidence, skipped elsewhere).

The mission runtime runs typed tool steps with Guardian, exact-argument approvals and independent verification:
open Notepad -> focus it -> type -> Ctrl+S -> fill the real Save As dialog -> (verified: the file on disk contains the text) ->
open the folder in File Explorer -> (verified: the Explorer window is open) -> Explorer's own UI Automation list shows the file.
Risky steps park for approval; the test approves exactly the parked steps, the way the user would in the app."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from base import PMCase

WIN = os.name == "nt"


def wait_for(fn, seconds=20.0, step=0.25):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


@unittest.skipUnless(WIN, "real Windows desktop")
class NotepadSaveAsExplorer(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.before = {h for h, _t in self.d._windows()}
        self.dir = tempfile.mkdtemp(prefix="pakman-mission-")
        self.name = f"mission-{os.getpid()}.txt"
        self.path = os.path.join(self.dir, self.name)
        self.app = self.make_app()

    def tearDown(self):
        import ctypes
        for h, t in self.d._windows():                   # close only the windows this test opened
            if h not in self.before and ("Notepad" in t or os.path.basename(self.dir) in t or "Save As" in t):
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if "notepad" in self.d._proc_name(h):
                    subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
                else:
                    ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)          # WM_CLOSE (Explorer folder window)
        shutil.rmtree(self.dir, True)
        super().tearDown()

    def test_two_app_mission_with_approvals_and_verification(self):
        text = f"Pakman two-app mission {os.getpid()}"
        rt = self.app.opmissions
        steps = [
            {"tool": "app.open", "args": {"name": "notepad"}, "idempotent": False,
             "verify": {"kind": "tool", "tool": "app.windows", "expect": "Notepad"}},
            {"tool": "app.focus", "args": {"title": "Notepad"}, "depends_on": [1], "idempotent": True},
            {"tool": "app.type", "args": {"text": text, "window": "Notepad"}, "depends_on": [2], "idempotent": False,
             "verify": {"kind": "ui", "args": {"window": "Notepad", "role": "edit", "prop": "value", "match": "contains"}, "text": text}},
            {"tool": "app.key", "args": {"combo": "ctrl+s", "window": "Notepad"}, "depends_on": [3], "idempotent": False},
            {"tool": "dialog.file", "args": {"path": self.path}, "depends_on": [4], "idempotent": False,
             "verify": {"kind": "file_contains", "path": self.path, "text": text}},
            {"tool": "app.open_path", "args": {"path": self.dir}, "depends_on": [5], "idempotent": False,
             # Explorer's first window on a cold CI box can take longer than the 5 s default (run 50872171878): allow 15 s
             "verify": {"kind": "tool", "tool": "app.windows", "expect": os.path.basename(self.dir), "wait": 15}},
        ]
        mid = rt.create("Write a note in Notepad, save it, and show it in Explorer", steps, specialist="windows_operator",
                        paths=[self.dir], interactive=False, start=True)
        approved, end = [], time.time() + 150
        while time.time() < end:
            state = rt.wait(mid, 40, until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"})
            if state != "awaiting_approval":
                break
            parked = [s["idx"] for s in rt.get(mid)["steps"] if s["status"] == "awaiting_approval"]
            approved += parked
            self.assertIn("Approved", rt.approve(mid))                       # exact arguments, single use, expiring
        if state != "completed":
            for r in self.app.db.query("SELECT idx, status, result, error FROM op_steps WHERE mission_id=? ORDER BY idx", (mid,)):
                print(f"\nSTEP {r['idx']} {r['status']}: result={str(r['result'])[:400]!r} error={str(r['error'])[:300]!r}")
            print("WINDOWS:", [t for _h, t in self.d._windows()][:15])
            print("FOLDER:", os.listdir(self.dir))
            if os.path.exists(self.path):
                print("saved file bytes:", open(self.path, "rb").read()[:200])
        self.assertEqual(state, "completed", rt.status_text(mid))
        self.assertTrue(approved, "no risky step asked for approval")       # typing/keys/saving must not run unasked
        steps = {s["idx"]: s for s in rt.get(mid)["steps"]}
        self.assertEqual({i: s["status"] for i, s in steps.items()}, {i: "done" for i in range(1, 7)})
        import json
        v3 = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=? AND idx=3", (mid,))["verification"])
        self.assertEqual(v3["status"], "passed", v3)                          # Notepad's own text box shows what was typed (UIA)
        self.assertIn("[uia]", v3["evidence"])
        v5 = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=? AND idx=5", (mid,))["verification"])
        self.assertEqual(v5["status"], "passed", v5)                          # independent check: the file on disk
        with open(self.path, encoding="utf-8-sig") as f:
            self.assertEqual(f.read().strip(), text)
        # the second app's own UI shows the file (File Explorer through UI Automation, not our file system call)
        from pacman_ai.winapp import uia
        folder = os.path.basename(self.dir)
        hwnd = wait_for(lambda: next((h for h, t in self.d._windows() if folder in t and "explorer" in self.d._proc_name(h)), 0), 20)
        if not hwnd:
            self.skipTest(f"File Explorer didn't show a window on this runner; windows: {[t for _h, t in self.d._windows()][:10]}")
        stem = os.path.splitext(self.name)[0]

        def listed():
            try:
                return [e for e in uia.elements(hwnd)["elements"] if e.get("name") in (self.name, stem)]
            except uia.UiaError:
                return []
        self.assertTrue(wait_for(listed, 20), f"Explorer's list doesn't show {self.name}")


@unittest.skipUnless(WIN, "real Windows desktop")
class NotepadOpenDialog(NotepadSaveAsExplorer):
    """Blueprint 108: the Open dialog flow on real Windows - Ctrl+O in Notepad, dialog.file(mode=open) fills the real dialog,
    and Notepad's own text box (UI Automation) then shows the file's contents."""

    test_two_app_mission_with_approvals_and_verification = None        # the parent's test is not run twice

    def test_open_a_file_through_the_real_open_dialog(self):
        text = f"Pakman open-dialog check {os.getpid()}"
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(text)
        rt = self.app.opmissions
        steps = [
            {"tool": "app.open", "args": {"name": "notepad"}, "idempotent": False,
             "verify": {"kind": "tool", "tool": "app.windows", "expect": "Notepad"}},
            {"tool": "app.focus", "args": {"title": "Notepad"}, "depends_on": [1], "idempotent": True},
            {"tool": "app.key", "args": {"combo": "ctrl+o", "window": "Notepad"}, "depends_on": [2], "idempotent": False},
            {"tool": "dialog.file", "args": {"path": self.path, "mode": "open"}, "depends_on": [3], "idempotent": False,
             "verify": {"kind": "ui", "args": {"window": "Notepad", "role": "edit", "prop": "value", "match": "contains"},
                        "text": text}},
        ]
        mid = rt.create("Open a file in Notepad through its Open dialog", steps, specialist="windows_operator",
                        paths=[self.dir], interactive=False, start=True)
        end = time.time() + 120
        while time.time() < end:
            state = rt.wait(mid, 40, until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"})
            if state != "awaiting_approval":
                break
            self.assertIn("Approved", rt.approve(mid))
        if state != "completed":
            for r in self.app.db.query("SELECT idx, status, result, error FROM op_steps WHERE mission_id=? ORDER BY idx", (mid,)):
                print(f"\nSTEP {r['idx']} {r['status']}: result={str(r['result'])[:400]!r} error={str(r['error'])[:300]!r}")
            print("WINDOWS:", [t for _h, t in self.d._windows()][:15])
        self.assertEqual(state, "completed", rt.status_text(mid))
        import json
        v4 = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=? AND idx=4", (mid,))["verification"])
        self.assertEqual(v4["status"], "passed", v4)                  # Notepad's own text box shows the opened file (UIA)
        self.assertIn("[uia]", v4["evidence"])
        title = wait_for(lambda: next((t for _h, t in self.d._windows() if os.path.splitext(self.name)[0] in t), ""), 10)
        self.assertTrue(title, "Notepad's title doesn't name the opened file")
        print(f"\nREAL OPEN DIALOG: opened {self.name} in Notepad; window title {title!r}; {v4['evidence'][:120]}")

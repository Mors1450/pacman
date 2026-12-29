"""Real-world mission benchmark on real Windows (owner priority 1, blueprint 10.0): written requests of growing difficulty,
across real apps, each planned by the Director from the WORDS (the instant parser here; the real-model job plans its own),
run as one mission with Guardian and approvals, and checked INDEPENDENTLY of Pakman's own step reports (files on disk,
windows open, Notepad's own text box through UI Automation).

Levels:
  1  one app            'open notepad'
  2  a file             'make a text file called <x> in documents saying <text>'
  3  two steps          'open notepad and type <text>'
  4  cross-app          'copy the order number from the PM bench page into notepad'
  5  cross-app + tidy   'copy the total from the PM bench page into <file>, then close all notepad windows'
  6-7 injected failures  the destination window / the source page isn't open: the mission must not report success
  10 type and save as   'open notepad, type <text> and save it as <file>': Save As filled with the full path, file read back
  9  cross-app, app closed 'copy the order number ... into notepad' with Notepad closed: opened, pasted, read back
  8  app not open yet    'type <text> in notepad' with no Notepad: opened first (by its program, not a title), then typed
Each prints PASS/FAIL with evidence; the test fails if any level fails (the parser path is deterministic, so a failure is a
real bug, not noise). CI-Windows evidence; skipped elsewhere."""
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

TAG = f"{os.getpid()}"
ORDER = f"ORD-{TAG}-5512"


@unittest.skipUnless(os.name == "nt" and _edge(), "real Windows with Edge")
class MissionBench(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai import paths
        from pacman_ai.winapp import desktop_win as d
        self.d = d
        self.before = {h for h, _t in d._windows()}
        self.docs = paths.known_folder("documents")
        self.made = []
        self.prof = tempfile.mkdtemp(prefix="pm-bench-")
        page = Path(self.prof) / "bench.html"
        page.write_text(f"<!doctype html><title>PM bench page</title><p>Order number: {ORDER}</p><p>Total: $77.25</p>", encoding="utf-8")
        self.edge = subprocess.Popen([_edge(), f"--user-data-dir={self.prof}", "--no-first-run", "--no-default-browser-check",
                                      "--new-window", page.as_uri()])
        self.assertTrue(wait_for(lambda: any("PM bench page" in t for _h, t in d._windows()), 60))
        self.app = self.make_app()

    def tearDown(self):
        self.close_notepads()
        subprocess.run(["taskkill", "/PID", str(self.edge.pid), "/T", "/F"], capture_output=True)
        for f in self.made:
            try:
                Path(f).unlink()
            except OSError:
                pass
        time.sleep(1)
        shutil.rmtree(self.prof, True)
        super().tearDown()

    def notepads(self):
        return [h for h, _t in self.d._windows() if h not in self.before and "notepad" in self.d._proc_name(h)]

    def close_notepads(self):
        for h in self.notepads():
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
        time.sleep(1)

    def notepad_text(self):
        from pacman_ai.winapp import uia
        out = []
        for h in self.notepads():
            try:
                out += [str(e.get("value") or "") for e in uia.elements(h, 400)["elements"] if e.get("type") in ("Edit", "Document")]
            except uia.UiaError:
                pass
        return "\n".join(out)

    def run_request(self, request):
        rt = self.app.opmissions
        mid, steps, how = rt.direct(request, interactive=False, use_model=False, from_user=True)
        state, end = "", time.time() + 120
        while time.time() < end:
            state = rt.wait(mid, 30, until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"})
            if state != "awaiting_approval":
                break
            rt.approve(mid)
        plan = "; ".join(f"{s.get('tool')}{s.get('args')}" for s in steps)
        if state != "completed":                                   # say WHY, so a failure is a finding, not a mystery
            for r in self.app.db.query("SELECT idx, status, result, error FROM op_steps WHERE mission_id=? ORDER BY idx", (mid,)):
                plan += f"\n    step {r['idx']} {r['status']}: {str(r['result'] or '')[:200]!r} {str(r['error'] or '')[:200]!r}"
        return state, how, plan

    def test_levels(self):
        from pacman_ai import paths
        from pacman_ai.winapp import uia
        h = next(h for h, t in self.d._windows() if "PM bench page" in t)
        wait_for(lambda: any(ORDER in str(e.get("name") or "") for e in uia.elements(h, 800).get("elements", [])), 30, 1)
        f2 = self.docs / f"pm-bench-{TAG}.txt"
        f5 = paths.known_folder("desktop") / f"pm-bench-orders-{TAG}.txt"   # a new bare-named file goes on the Desktop
        f10 = paths.known_folder("desktop") / f"pm-bench-ten-{TAG}.txt"
        self.made += [f2, f5, f10]
        levels = [
            (1, "open notepad", lambda: bool(wait_for(self.notepads, 15))),
            (2, f"make a text file called pm-bench-{TAG}.txt in documents saying bench level two",
             lambda: f2.is_file() and f2.read_text(encoding="utf-8").strip() == "bench level two"),
            (3, f"open notepad and type bench level three {TAG}",
             lambda: bool(wait_for(lambda: f"bench level three {TAG}" in self.notepad_text(), 10))),
            (10, f"open notepad, type bench level ten {TAG} and save it as pm-bench-ten-{TAG}.txt",   # Save As box filled, file checked
             lambda: f10.is_file() and f"bench level ten {TAG}" in f10.read_text(encoding="utf-8", errors="replace")),
            (8, f"type bench level eight {TAG} in notepad",                     # Notepad isn't open: opened first, then typed
             lambda: bool(wait_for(lambda: f"bench level eight {TAG}" in self.notepad_text(), 10))),
            (4, "copy the order number from the PM bench page into notepad",
             lambda: bool(wait_for(lambda: ORDER in self.notepad_text(), 10))),
            (9, "copy the order number from the PM bench page into notepad",     # Notepad closed: opened first, pasted, read back
             lambda: bool(wait_for(lambda: ORDER in self.notepad_text(), 10))),
            (5, f"copy the total from the PM bench page into pm-bench-orders-{TAG}.txt, then close all notepad windows",
             lambda: f5.is_file() and "$77.25" in f5.read_text(encoding="utf-8") and bool(wait_for(lambda: not self.notepads(), 10))),
        ]
        results = []
        for n, request, check in levels:
            if n == 10:
                self.close_notepads()
            if n in (4,):
                self.close_notepads()
                subprocess.Popen(["notepad.exe"])
                wait_for(self.notepads, 15)
            if n == 9:
                self.close_notepads()
            if n == 5:                                                  # an empty Notepad: closing it asks nothing
                self.close_notepads()
                subprocess.Popen(["notepad.exe"])
                wait_for(self.notepads, 15)
            t0 = time.time()
            try:
                state, how, plan = self.run_request(request)
                ok = bool(check())
            except Exception as e:  # noqa: BLE001 - a level that crashes is a FAIL with its reason
                state, how, plan, ok = f"error: {type(e).__name__}: {e}", "", "", False
            results.append((n, ok))
            print(f"[BENCH L{n} {'PASS' if ok else 'FAIL'}] {time.time() - t0:5.1f}s mission={state} plan({how}): {plan[:900]}")
            if n == 3:
                self.close_notepads()
        # injected failures: the mission must NOT report success, and nothing may be typed anywhere
        self.close_notepads()
        for n, request, why in ((6, "copy the order number from the PM bench page into the PM missing window", "no such window is open"),
                                (7, "copy the order number from the PM missing page into notepad", "the source page isn't open")):
            if n == 7:
                subprocess.Popen(["notepad.exe"])
                wait_for(self.notepads, 15)
            t0 = time.time()
            try:
                state, how, plan = self.run_request(request)
                ok = state not in ("completed",) and ORDER not in self.notepad_text()
            except ValueError as e:                                       # refused at planning time is also honest
                state, how, plan, ok = f"not planned: {e}", "", "", True
            results.append((n, ok))
            print(f"[BENCH L{n} {'PASS' if ok else 'FAIL'}] {time.time() - t0:5.1f}s ({why}) mission={state} - must not claim success")
        passed = sum(ok for _n, ok in results)
        print(f"MISSION BENCH (parser plans, real Windows): {passed}/{len(results)} levels passed and verified independently")
        self.assertEqual([n for n, ok in results if not ok], [])


if __name__ == "__main__":
    unittest.main()

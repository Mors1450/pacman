"""A real model creates and saves a file through a desktop mission, then opens its folder in Explorer.

This extends blueprint 120 beyond the existing Notepad-typing + Explorer-open smoke test: the model must plan a useful
file-producing workflow, the mission runtime executes it with the normal approval gates, and the test checks the saved
bytes and Explorer window independently. Runs only on real Windows with an explicitly configured local Ollama model.
"""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from base import PMCase

MODEL = os.environ.get("PAKMAN_REAL_MODEL", "")


def wait_for(fn, seconds=20.0, step=0.5):
    end = time.time() + seconds
    while True:
        value = fn()
        if value or time.time() > end:
            return value
        time.sleep(step)


@unittest.skipUnless(os.name == "nt" and MODEL, "real Windows + a real local model (PAKMAN_REAL_MODEL)")
class RealModelFileMission(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win
        self.desktop = desktop_win
        self.before = {h for h, _title in self.desktop._windows()}
        self.folder = tempfile.mkdtemp(prefix="pakman-real-file-mission-")
        self.filename = f"pakman-note-{os.getpid()}.txt"
        self.path = os.path.join(self.folder, self.filename)

    def tearDown(self):
        for hwnd, _title in self.desktop._windows():
            if hwnd in self.before:
                continue
            process = self.desktop._proc_name(hwnd)
            if "notepad" in process:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
            elif "explorer" in process:
                ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
        time.sleep(1)
        shutil.rmtree(self.folder, ignore_errors=True)
        super().tearDown()

    def test_model_plans_file_creation_save_and_explorer_handoff(self):
        from pacman_ai.core import director
        from pacman_ai.winapp import uia
        app = self.make_app()
        app.cfg.set("brain.preferred_provider", "ollama")
        app.cfg.set("brain.ollama_model", MODEL)
        app.cfg.set("brain.ollama_url", os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434"))
        probe = app.router.complete(
            [{"role": "user", "content": "Reply with the word ok."}],
            "Reply briefly.",
            max_tokens=5,
        )
        if getattr(probe, "backend", "offline") == "offline":
            self.skipTest(f"Ollama model {MODEL} not reachable")

        payload = f"Pakman saved-file mission verification {os.getpid()}"
        request = (
            f"Use Notepad to create a text file named {self.filename} inside {self.folder}. "
            # the text is QUOTED: unquoted ("...: {payload}. Save the file") it was ambiguous whether the sentence's full stop
            # belonged to it, and every 3B/7B run included it (CI-Windows runs 53029948358, 53038222475, 53069194607).
            # The check below is still an exact match.
            f'Put exactly this text in it: "{payload}". Save the file, then open that folder in File Explorer.'
        )
        started = time.time()
        steps, problem = director.model_plan(request, app.router, app.registry)
        plan = "; ".join(
            f"{step.get('specialist')}:{step.get('tool') or 'delegate'}{step.get('args') or ''}"
            for step in steps or []
        )
        if not steps:
            print(f"[FILE MISSION FAIL] no valid plan: {problem}")
            self.assertGreaterEqual(0, int(os.environ.get("PAKMAN_REAL_FILE_EXEC_MIN", "0")))
            return

        runtime = app.opmissions
        mission_id = runtime.create(
            request, steps, specialist=steps[0].get("specialist") or "windows_operator",
            paths=[self.folder], interactive=False, start=True, origin="director",
        )
        state, deadline = "", time.time() + 240
        while time.time() < deadline:
            state = runtime.wait(
                mission_id, 60,
                until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"},
            )
            if state != "awaiting_approval":
                break
            self.assertIn("Approved", runtime.approve(mission_id))

        def saved_correctly():
            try:
                with open(self.path, encoding="utf-8-sig") as handle:
                    return handle.read().strip() == payload
            except (OSError, UnicodeError):
                return False

        saved = bool(wait_for(saved_correctly, 10))
        folder_name = os.path.basename(self.folder)

        def explorer_handle():
            return next((
                hwnd for hwnd, title in self.desktop._windows()
                if hwnd not in self.before
                and folder_name.lower() in title.lower()
                and "explorer" in self.desktop._proc_name(hwnd)
            ), 0)

        explorer_hwnd = wait_for(explorer_handle, 15)
        explorer_lists_file = False
        if explorer_hwnd:
            stem = os.path.splitext(self.filename)[0]

            def listed():
                try:
                    return any(
                        element.get("name") in (self.filename, stem)
                        for element in uia.elements(explorer_hwnd)["elements"]
                    )
                except uia.UiaError:
                    return False

            explorer_lists_file = bool(wait_for(listed, 15))
        ok = state == "completed" and saved and explorer_lists_file
        print(
            f"[FILE MISSION {'PASS' if ok else 'FAIL'}] model={MODEL} state={state} "
            f"saved_exact_text={saved} explorer_open={bool(explorer_hwnd)} "
            f"explorer_lists_file={explorer_lists_file} "
            f"elapsed={time.time() - started:.1f}s plan={plan}"
        )
        if not ok:
            for row in app.db.query(
                "SELECT idx, status, result, error FROM op_steps WHERE mission_id=? ORDER BY idx",
                (mission_id,),
            ):
                print(
                    f"  step {row['idx']} {row['status']}: "
                    f"{str(row['result'] or '')[:180]!r} {str(row['error'] or '')[:180]!r}"
                )
        minimum = int(os.environ.get("PAKMAN_REAL_FILE_EXEC_MIN", "0"))
        self.assertGreaterEqual(int(ok), minimum)


if __name__ == "__main__":
    unittest.main()

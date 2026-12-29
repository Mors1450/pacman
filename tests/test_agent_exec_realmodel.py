"""A REAL model plans a desktop request and the mission runtime EXECUTES it on real Windows (blueprint 120).

Runs only on Windows when PAKMAN_REAL_MODEL names a local Ollama model (the CI job `real-model-agents`). Nothing is
scripted: `director.model_plan` (the model, never the instant parser) turns the request into steps; the mission runtime
runs them with Guardian, parks the risky ones for approval, and the test approves exactly what parked, as the user would.
The outcome is then checked INDEPENDENTLY of Pakman's own reports: a new Notepad window whose own text box (UI
Automation) contains the text, and a new File Explorer window.

The result is REPORTED (k of n runs). The test fails only when the harness breaks, or the pass count is below
PAKMAN_REAL_EXEC_MIN (default 0: report only, because a 3B CPU model's plans swing from run to run)."""
import ctypes
import os
import subprocess
import time
import unittest

from base import PMCase

MODEL = os.environ.get("PAKMAN_REAL_MODEL", "")


def wait_for(fn, seconds=20.0, step=0.5):
    end = time.time() + seconds
    while True:
        v = fn()
        if v or time.time() > end:
            return v
        time.sleep(step)


@unittest.skipUnless(os.name == "nt" and MODEL, "real Windows + a real local model (PAKMAN_REAL_MODEL)")
class RealModelExecutes(PMCase):
    def setUp(self):
        super().setUp()
        from pacman_ai.winapp import desktop_win
        self.d = desktop_win
        self.before = {h for h, _t in self.d._windows()}

    def close_new(self):
        for h, _t in self.d._windows():                      # close only the windows this test's missions opened
            if h in self.before:
                continue
            name = self.d._proc_name(h)
            if "notepad" in name:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                subprocess.run(["taskkill", "/PID", str(pid.value), "/F"], capture_output=True)
            elif "explorer" in name:
                ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)       # WM_CLOSE
        time.sleep(2)

    def tearDown(self):
        self.close_new()
        super().tearDown()

    def new_windows(self, proc):
        return [h for h, _t in self.d._windows() if h not in self.before and proc in self.d._proc_name(h)]

    def test_model_planned_two_app_request_runs_and_is_verified(self):
        from pacman_ai.core import director
        from pacman_ai.winapp import uia
        app = self.make_app()
        app.cfg.set("brain.preferred_provider", "ollama")
        app.cfg.set("brain.ollama_model", MODEL)
        app.cfg.set("brain.ollama_url", os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434"))
        probe = app.router.complete([{"role": "user", "content": "Reply with the word ok."}], "Reply briefly.", max_tokens=5)
        if getattr(probe, "backend", "offline") == "offline":
            self.skipTest(f"Ollama model {MODEL} not reachable")
        runs, wins, rt = int(os.environ.get("PAKMAN_REAL_EXEC_RUNS", "2")), 0, app.opmissions
        for run in range(1, runs + 1):
            text = f"Pakman model check {os.getpid()}-{run}"
            request = f"Open Notepad and type '{text}' in it, then open File Explorer"
            t0 = time.time()
            steps, problem = director.model_plan(request, app.router, app.registry)
            plan = "; ".join(f"{s.get('specialist')}:{s.get('tool') or 'delegate'}{s.get('args') or ''}" for s in steps or [])
            if not steps:
                print(f"[EXEC FAIL] run {run}: no valid plan ({problem})")
                continue
            mid = rt.create(request, steps, specialist=steps[0].get("specialist") or "windows_operator", interactive=False,
                            start=True, origin="director")
            state, end = "", time.time() + 180
            while time.time() < end:
                state = rt.wait(mid, 5, until={"completed", "partial", "failed", "blocked", "cancelled", "awaiting_approval"})
                if state in ("completed", "partial", "failed", "blocked", "cancelled"):
                    break
                if rt._waiting_steps(mid, None):              # a step parked - even while another branch is still running
                    rt.approve(mid)                           # what parked, exactly, as the user would in the app
            # independent checks - not Pakman's own step results
            pads = wait_for(lambda: self.new_windows("notepad"), 10)

            def typed():
                for h in self.new_windows("notepad"):
                    try:
                        if any(text in str(e.get("value") or "") for e in uia.elements(h, 300)["elements"]):
                            return True
                    except uia.UiaError:
                        pass
                return False
            has_text = bool(pads) and bool(wait_for(typed, 10))
            explorer = bool(wait_for(lambda: self.new_windows("explorer"), 15))
            ok = has_text and explorer
            wins += ok
            print(f"[EXEC {'PASS' if ok else 'FAIL'}] run {run} {time.time() - t0:5.1f}s mission={state} notepad_text={has_text} "
                  f"explorer={explorer} plan: {plan}")
            if not ok:
                for r in app.db.query("SELECT idx, status, result, error FROM op_steps WHERE mission_id=? ORDER BY idx", (mid,)):
                    print(f"    step {r['idx']} {r['status']}: {str(r['result'] or '')[:160]!r} {str(r['error'] or '')[:160]!r}")
            self.close_new()
        print(f"REAL-MODEL EXECUTED: {wins}/{runs} model-planned two-app requests ran and were verified independently, with {MODEL}")
        self.assertGreaterEqual(wins, int(os.environ.get("PAKMAN_REAL_EXEC_MIN", "0")))


if __name__ == "__main__":
    unittest.main()

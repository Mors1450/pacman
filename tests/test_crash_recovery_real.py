"""Fault injection with a REAL process crash (blueprint 586): a child Pakman process starts a mission, its step begins (it
leaves a marker on disk) and the process is killed hard (SIGKILL / TerminateProcess) mid-step. A fresh Pakman on the same
data then recovers it: the non-idempotent step is marked 'uncertain' and NOT run again; a retry-safe step goes back to
pending. The steps are labelled MOCK tools; the app, SQLite store, mission runtime and recovery are real."""
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

from base import PMCase
from test_v90_operator_missions import TESTER, add_test_tools

from pacman_ai.ext.registry import Tool

ROOT = Path(__file__).resolve().parents[1]
CHILD = textwrap.dedent(r"""
    import sys, time
    sys.path[:0] = [{root!r}, {tests!r}]
    from pathlib import Path
    from pacman_ai.app import PacMan
    from pacman_ai.ext.registry import Tool
    from test_v90_operator_missions import add_test_tools
    marker = Path({marker!r})
    def slow(tag=""):
        with open(marker, "a", encoding="utf-8") as f:
            f.write("started " + tag + "\n")
        time.sleep(120)                                  # the parent kills us during this
        with open(marker, "a", encoding="utf-8") as f:
            f.write("finished " + tag + "\n")
        return "done"
    app = PacMan()
    add_test_tools(app)
    app.registry.register(Tool("t.crashy", "MOCK: slow non-idempotent effect", {{"tag?": "label"}}, slow, 1, "test"))
    app.registry.register(Tool("t.crashread", "MOCK: slow read", {{"tag?": "label"}}, slow, 0, "test"))
    rt = app.opmissions
    steps = [{{"tool": {tool!r}, "args": {{"tag": "x"}}, "specialist": "tester", "idempotent": {safe!r}, "max_retries": 2 if {safe!r} else 0}}]
    mid = rt.create("crash test", steps, specialist="tester", interactive=False, start=True)
    print("MISSION", mid, flush=True)
    time.sleep(300)
""")


class RealCrash(PMCase):
    def run_and_kill(self, tool, safe):
        marker = Path(self.home) / "marker.txt"
        script = Path(self.home) / "child.py"
        script.write_text(CHILD.format(root=str(ROOT), tests=str(ROOT / "tests"), marker=str(marker), tool=tool, safe=safe),
                          encoding="utf-8")
        env = dict(os.environ, PACMAN_HOME=self.home)
        p = subprocess.Popen([sys.executable, str(script)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            end = time.time() + 90
            while time.time() < end and not (marker.exists() and "started" in marker.read_text(encoding="utf-8")):
                if p.poll() is not None:
                    self.fail("child exited early:\n" + p.stdout.read()[-2000:])
                time.sleep(0.1)
            self.assertTrue(marker.exists(), "the step never started")
        finally:
            p.kill()                                     # SIGKILL on POSIX, TerminateProcess on Windows: no cleanup runs
            p.wait(30)
        return marker

    def fresh_app(self):
        from pacman_ai.core import specialists as SP
        SP.SPECIALISTS["tester"] = TESTER                # the test-only role must exist before the app's own start-up recovery
        app = self.make_app()
        add_test_tools(app)
        app.registry.register(Tool("t.crashy", "MOCK", {"tag?": "label"}, lambda tag="": self.fail("re-ran a non-idempotent step"), 1, "test"))
        app.registry.register(Tool("t.crashread", "MOCK", {"tag?": "label"}, lambda tag="": "read again", 0, "test"))
        return app

    def test_killed_mid_step_is_never_repeated(self):
        marker = self.run_and_kill("t.crashy", False)
        app = self.fresh_app()
        rt = app.opmissions
        m = app.db.one("SELECT id, status FROM op_missions ORDER BY id DESC LIMIT 1")
        # nothing called by hand: Pakman's own start-up recovery handled the crashed mission
        self.assertTrue(any(j["event"] == "recovered" for j in rt.journal(m["id"])))
        view = rt.get(m["id"])
        print(f"\nREAL CRASH: mission {m['id']} after kill + recovery: {view['status']} / {view['steps'][0]['status']}")
        self.assertEqual(view["status"], "blocked")
        self.assertIn("a step needs your check", view["note"])
        self.assertEqual(view["steps"][0]["status"], "uncertain")
        time.sleep(0.5)
        self.assertEqual(marker.read_text(encoding="utf-8").count("started"), 1)  # ran once, before the crash
        self.assertNotIn("finished", marker.read_text(encoding="utf-8"))

    def test_killed_retry_safe_step_goes_back_to_pending(self):
        self.run_and_kill("t.crashread", True)
        app = self.fresh_app()
        rt = app.opmissions
        m = app.db.one("SELECT id FROM op_missions ORDER BY id DESC LIMIT 1")
        view = rt.get(m["id"])
        print(f"\nREAL CRASH (retry-safe): {view['status']} / {view['steps'][0]['status']}")
        self.assertEqual(view["status"], "paused")
        self.assertEqual(view["steps"][0]["status"], "pending")
        self.assertTrue(any(json.loads(j["data"]).get("outcome", "").startswith("retry-safe") for j in rt.journal(m["id"])
                            if j["event"] == "recovered"))

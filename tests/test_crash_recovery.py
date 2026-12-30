"""Blueprint 184 (P0): recovery after Pakman's process really DIES mid-mission (killed, like a crash or power cut).

A real child process runs a mission on its own data folder and is killed (SIGKILL / taskkill /F) while step 2 is running. A
NEW process then opens the same data. Checked from the files on disk, not from Pakman's reports:
  * step 1 (a real file write) is kept and never re-run;
  * the step that was running is 'uncertain' (it may or may not have happened) and is NOT silently re-run;
  * after you say 'retry', the mission finishes and each effect happened exactly once more than before.
The step tools are small test tools registered by this file (labelled); the crash, the restart and the files are real."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHILD = r'''
import os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["PACMAN_HOME"] = sys.argv[2]
marks = sys.argv[3]
from pacman_ai.app import PacMan
from pacman_ai.ext.registry import Tool
from pacman_ai.core import specialists as SP
SP.SPECIALISTS["crashtest"] = SP.Specialist("crashtest", "Crash test", "tests only", "TEST.", ("crash.*",), SP.Budget(6, 20, 600),
                                            role="windows_operator")
def mark(tag=""):
    with open(marks, "a", encoding="utf-8") as f:
        f.write(tag + "\n")
        f.flush(); os.fsync(f.fileno())
    return "marked " + tag
def slow(tag=""):
    mark(tag + "-started")
    time.sleep(120)
    return "finished"
app = PacMan()
app.registry.register(Tool("crash.mark", "test: write a line", {"tag?": "label"}, mark, 1, "test"))
app.registry.register(Tool("crash.slow", "test: a long step", {"tag?": "label"}, slow, 1, "test"))
mid = app.opmissions.create("crash test", [
    {"tool": "crash.mark", "args": {"tag": "one"}},
    {"tool": "crash.slow", "args": {"tag": "two"}, "depends_on": [1]},
    {"tool": "crash.mark", "args": {"tag": "three"}, "depends_on": [2]},
], specialist="crashtest", interactive=False, start=True)
print("MID", mid, flush=True)
time.sleep(600)
'''


def register():
    from pacman_ai.core import specialists as SP
    from pacman_ai.ext.registry import Tool
    SP.SPECIALISTS["crashtest"] = SP.Specialist("crashtest", "Crash test", "tests only", "TEST.", ("crash.*",), SP.Budget(6, 20, 600),
                                                role="windows_operator")


class RealCrash(unittest.TestCase):
    def test_killed_mid_mission_then_restarted(self):
        home = tempfile.mkdtemp(prefix="pm-crash-")
        self.addCleanup(__import__("shutil").rmtree, home, True)
        marks = Path(home) / "marks.txt"
        script = Path(tempfile.mkdtemp(prefix="pm-crash-script-")) / "child.py"
        script.write_text(CHILD, encoding="utf-8")
        env = dict(os.environ, PACMAN_HOME=home, PYTHONIOENCODING="utf-8")
        child = subprocess.Popen([sys.executable, str(script), str(ROOT), home, str(marks)], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, env=env)
        try:
            mid = None
            end = time.time() + 120
            while time.time() < end and mid is None:
                line = child.stdout.readline()
                if line.startswith("MID "):
                    mid = int(line.split()[1])
            self.assertIsNotNone(mid, "the child never started its mission")
            end = time.time() + 60
            while time.time() < end and not (marks.exists() and "two-started" in marks.read_text(encoding="utf-8")):
                time.sleep(0.2)
            self.assertIn("two-started", marks.read_text(encoding="utf-8"))
        finally:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(child.pid, signal.SIGKILL)
            child.wait(30)
        self.assertNotEqual(child.returncode, 0)                                # it really died
        self.assertEqual(marks.read_text(encoding="utf-8").split(), ["one", "two-started"])

        # a NEW process (this one) opens the same data
        old_home = os.environ.get("PACMAN_HOME")
        self.addCleanup(lambda: os.environ.__setitem__("PACMAN_HOME", old_home) if old_home else os.environ.pop("PACMAN_HOME", None))
        os.environ["PACMAN_HOME"] = home
        from pacman_ai.app import PacMan
        from pacman_ai.ext.registry import Tool
        register()                                    # before start-up: start-up itself looks at interrupted missions
        app = PacMan()
        self.addCleanup(app.stop_services)

        def mark(tag=""):
            with open(marks, "a", encoding="utf-8") as f:
                f.write(tag + "\n")
            return "marked " + tag
        app.registry.register(Tool("crash.mark", "test: write a line", {"tag?": "label"}, mark, 1, "test"))
        app.registry.register(Tool("crash.slow", "test: a long step", {"tag?": "label"}, lambda tag="": mark(tag + "-done") or "done", 1, "test"))
        app.opmissions.recover()
        m = app.opmissions.get(mid)
        print(f"\nREAL CRASH RECOVERY: mission {mid} is {m['status']} ({m.get('note')}); steps "
              f"{[s['status'] for s in m['steps']]}")
        self.assertEqual([s["status"] for s in m["steps"]], ["done", "uncertain", "pending"])
        self.assertEqual(m["status"], "blocked")
        self.assertIn("interrupted by a restart", m.get("note") or "")
        self.assertEqual(marks.read_text(encoding="utf-8").split(), ["one", "two-started"])   # nothing re-ran by itself
        app.opmissions.resolve(mid, 2, "retry")                               # you checked: run it again
        state = app.opmissions.wait(mid, 30)
        self.assertEqual(state, "completed", app.opmissions.status_text(mid))
        self.assertEqual(marks.read_text(encoding="utf-8").split(), ["one", "two-started", "two-done", "three"])   # once each


if __name__ == "__main__":
    unittest.main()

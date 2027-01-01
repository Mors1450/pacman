"""'Make me a cinematic turtle animation in Notepad': one script written by the model, checked, saved, opened. MOCK model and
MOCK opener (unit). The real Notepad window is exercised in tests/test_quickscript_win.py (CI-Windows)."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.dev import quickscript as Q

GOOD = "Here you go!\n```python\nimport turtle\nscreen = turtle.Screen()\nt = turtle.Turtle()\nt.forward(50)\nturtle.done()\n```\nEnjoy."
BAD = "```python\nimport turtle\nfor i in range(10)\n    turtle.forward(i)\n```"


class FakeRouter:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, messages, system, **kw):
        self.calls.append(messages)
        return mock.Mock(text=self.replies.pop(0), backend="ollama")


class WriteScript(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_writes_compiles_saves_and_opens(self):
        opened = []
        out = Q.write_script(FakeRouter(GOOD), "make me a cinematic turtle animation in python in notepad", "notepad",
                             folder=self.dir, opener=lambda p, app: opened.append((p, app)),
                             windows=lambda: [(1, "cinematic_turtle_animation.py - Notepad")], wait=0.5)
        files = list(self.dir.glob("*.py"))
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].read_text().startswith("import turtle"))      # the prose around the code is gone
        self.assertNotIn("Enjoy", files[0].read_text())
        self.assertEqual(opened, [(str(files[0]), "notepad")])
        self.assertIn("opened it in Notepad", out)
        self.assertIn("compiles (not run yet)", out)

    def test_syntax_error_gets_one_repair(self):
        r = FakeRouter(BAD, GOOD)
        out = Q.write_script(r, "turtle spiral in python", "", folder=self.dir)
        self.assertEqual(len(r.calls), 2)
        self.assertIn("syntax error", r.calls[1][-1]["content"])
        self.assertIn("fixed one syntax error", out)

    def test_still_broken_is_not_saved(self):
        with self.assertRaisesRegex(RuntimeError, "still has a syntax error"):
            Q.write_script(FakeRouter(BAD, BAD), "turtle spiral in python", "", folder=self.dir)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_no_model_says_so(self):
        r = FakeRouter("")
        r.complete = lambda *a, **k: mock.Mock(text="", backend="offline")
        with self.assertRaisesRegex(RuntimeError, "no AI model answered"):
            Q.write_script(r, "turtle spiral in python", "", folder=self.dir)

    def test_never_overwrites(self):
        for _ in range(2):
            Q.write_script(FakeRouter(GOOD), "turtle spiral in python", "", folder=self.dir)
        self.assertEqual(len(list(self.dir.glob("*.py"))), 2)

    def test_run_needs_a_script_and_reports_a_crash(self):
        with self.assertRaisesRegex(FileNotFoundError, "no script to run"):
            Q.run_script(folder=self.dir)
        (self.dir / "a.py").write_text("raise SystemExit(3)\n")
        with self.assertRaisesRegex(RuntimeError, "exit code 3"):
            Q.run_script(folder=self.dir, popen=lambda argv, cwd: mock.Mock(poll=lambda: 3))


class Routing(PMCase):
    def test_owner_phrases(self):
        for q in ("can you code something for me in notepad make me a cinimatic python code with turtle",
                  "make me a cinimatic code with turtle for python in notepad"):
            self.assertEqual(offline.intent(q)["tool"], "code.script", q)
        self.assertEqual(offline.intent("run it")["tool"], "code.run_script")          # it used to run the command "it"
        self.assertEqual(offline.intent("play it")["tool"], "media.control")           # music still wins "play it"
        self.assertEqual(offline.intent("open notepad")["tool"], "app.open")

    def test_running_model_code_asks_first(self):
        app = self.make_app()
        self.assertEqual(app.registry.get("code.run_script").risk({})[0], 3)
        self.assertLessEqual(app.registry.get("code.script").risk, 1)


if __name__ == "__main__":
    unittest.main()

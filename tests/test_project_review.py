"""'Check my projects and tell me what needs attention' (owner's vision list). Real projects in temp folders, the real scanner
(git used when installed), real tool and parser."""
import shutil
import subprocess
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import offline
from pacman_ai.dev import scanner


class ProjectReview(PMCase):
    def setUp(self):
        super().setUp()
        self.uhome = Path(self.home) / "userhome"
        self.good = self.uhome / "Documents" / "GitHub" / "tidy-app"
        self.bad = self.uhome / "source" / "repos" / "messy-app"
        for d in (self.good / "tests", self.bad):
            d.mkdir(parents=True)
        (self.good / "main.py").write_text("print('hi')\n")
        (self.good / "tests" / "test_main.py").write_text("def test(): pass\n")
        (self.bad / "main.py").write_text("\n".join(["# TODO fix"] * 12) + "\nKEY = 'AKIA' + 'ABCDEFGHIJKLMNOP'  # AKIAABCDEFGHIJKLMNOP\n")

    def test_attention_items(self):
        self.assertEqual(scanner.attention(str(self.good)), [])
        got = dict((what.split()[0], lvl) for lvl, what in scanner.attention(str(self.bad)))
        self.assertEqual(got.get("no"), "low")                                 # no tests folder
        self.assertEqual(got.get("12"), "low")                                 # 12 TODO markers
        self.assertTrue(any(lvl == "high" for lvl, _ in scanner.attention(str(self.bad))))   # possible secret

    def test_uncommitted_and_unpushed_work_when_git_is_installed(self):
        if not shutil.which("git"):
            self.skipTest("git isn't installed here")
        run = lambda *a: subprocess.run(["git", *a], cwd=self.good, capture_output=True, text=True)   # noqa: E731
        run("init", "-q")
        run("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        (self.good / "main.py").write_text("print('changed')\n")
        self.assertIn(("medium", "1 uncommitted change(s)"), scanner.attention(str(self.good)))

    def test_the_tool_puts_projects_that_need_work_first(self):
        app = self.make_app()
        with mock.patch("pathlib.Path.home", return_value=self.uhome):
            out = app.registry.get("project.review").fn()
        self.assertTrue(out.startswith("messy-app"), out)
        self.assertIn("Nothing flagged: tidy-app", out)

    def test_scan_output_is_unchanged(self):
        out = scanner.scan(str(self.good))
        self.assertIn("Tests: tests", out)
        self.assertIn("Git: not a repository", out)

    def test_routes(self):
        i = offline.intent
        self.assertEqual(i("check my projects and tell me what needs attention"), {"tool": "project.review", "args": {}})
        self.assertEqual(i("check my website project")["args"], {"name": "website"})
        self.assertEqual(i("check my computer's performance")["tool"], "health.report")
        self.assertEqual(i("clean up unnecessary files")["tool"], "cleanup.run")
        self.assertEqual(i("research ai assistants and prepare a report")["args"], {"topic": "ai assistants"})
        self.assertNotEqual(i("open my development environment")["tool"], "app.open")   # not an app called that
        self.assertEqual(i("what does my day look like")["tool"], "briefing.run")        # was a PICTURE of "my day"
        self.assertEqual(i("what should i do today")["tool"], "briefing.run")
        self.assertEqual(i("what does my week look like")["tool"], "calendar.week")
        self.assertEqual(i("what does a red panda look like")["tool"], "image.show")      # real picture requests unchanged


class ProjectExplain(ProjectReview):
    def test_this_project_asks_which_when_there_are_several(self):
        app = self.make_app()
        with mock.patch("pathlib.Path.home", return_value=self.uhome):
            fn = app.registry.get("project.explain").fn
            with self.assertRaises(LookupError) as e:
                fn("")
            self.assertEqual(len(e.exception.choice["options"]), 2)            # a mission asks instead of guessing
            out = fn("messy app")
        self.assertIn("Project: messy-app", out)
        self.assertIn("Needs attention", out)

    def test_routes_explain(self):
        self.assertEqual(offline.intent("learn how this project works and help me improve it"), {"tool": "project.explain", "args": {"name": ""}})
        self.assertEqual(offline.intent("explain how my website project works")["args"], {"name": "website"})


class FixAndTest(ProjectReview):
    """'Fix the errors in my code' (vision list). The code agent is a recorder here (it needs a model); lookup, risk and routing are real."""

    def test_fix_asks_first_and_reaches_the_right_folder(self):
        app = self.make_app()
        calls = []
        app.code_agent.run = lambda spec, path, *a, **k: calls.append(path) or "tests PASSED"     # recorder
        with mock.patch("pathlib.Path.home", return_value=self.uhome):
            t = app.registry.get("project.fix")
            self.assertGreaterEqual(t.risk({"name": "messy app"})[0], 3)                 # changes your code: asks first
            self.assertEqual(t.fn("messy app"), "tests PASSED")
            with self.assertRaises(LookupError):                                        # "my code" with 2 projects: which one?
                t.fn("")
        self.assertEqual(calls, [str(self.bad.resolve())])

    def test_routes_fix_and_test(self):
        self.assertEqual(offline.intent("fix the errors in my code"), {"tool": "project.fix", "args": {"name": ""}})
        self.assertEqual(offline.intent("fix the bugs in my website project")["args"], {"name": "website"})
        self.assertEqual(offline.intent("run the tests for my budget project"), {"tool": "project.test", "args": {"name": "budget"}})
        self.assertEqual(offline.intent("run notepad")["tool"], "terminal.run")


class DevEnvironment(PMCase):
    """'Open my development environment': your own routine wins; otherwise the project in VS Code; never a guessed project.
    Opening apps is a labelled FAKE (recorder); the routine store, project finder and routing are real."""
    def setUp(self):
        super().setUp()
        self.uhome = Path(self.home) / "userhome"
        (self.uhome / "Documents" / "GitHub" / "site").mkdir(parents=True)

    def test_routine_first_then_project_in_vs_code(self):
        app = self.make_app()
        opened = []
        with mock.patch("pathlib.Path.home", return_value=self.uhome), \
             mock.patch("pacman_ai.computer.desk.open_app", lambda a, arg="": opened.append((a, arg)) or f"launched {a}"):
            out = app.registry.get("dev.environment").fn()
            self.assertEqual(opened, [("vs code", str((self.uhome / "Documents" / "GitHub" / "site").resolve()))])
            self.assertIn("in vs code", out)
            self.assertIn("save this layout as coding", out)
            ran = []
            app.protocols.save("coding", "open notepad")
            with mock.patch.object(app.protocols, "run", lambda name, approver=None: ran.append(name) or "ran coding"):
                self.assertEqual(app.registry.get("dev.environment").fn(), "ran coding")
            self.assertEqual(ran, ["coding"])

    def test_two_projects_ask_which(self):
        app = self.make_app()
        (self.uhome / "Documents" / "GitHub" / "game").mkdir(parents=True)
        with mock.patch("pathlib.Path.home", return_value=self.uhome):
            with self.assertRaises(Exception) as e:
                app.registry.get("dev.environment").fn()
        self.assertIn("Which project?", str(e.exception))

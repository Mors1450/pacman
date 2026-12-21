"""Your projects by name, and 'write X, run its test, tell me if it passed' as ONE code.build step (owner priority 2026-12-21).

Measured failures this fixes (CI run 50748352805, real qwen2.5 3B/7B):
- 'Write a small Python script that prints hello, run its test, and tell me if it passed' failed 6/6: the parser didn't know
  "small", and the testing half became invented steps (code.write, dev.test with no path, empty delegated tasks);
- 'open vs code and open my website project' became app.open_many("vs code, open my website project").
Real parser, registry, scopes and folders on disk. Only the Windows launch calls are replaced with recorders (labelled below)."""
import os
from pathlib import Path

from base import PMCase
from pacman_ai.computer import projects
from pacman_ai.core import director, offline
from pacman_ai.core.verifyact import Verifier


class BuildPlans(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def plan(self, q):
        return director.parser_plan(q, offline.intent, self.app.registry)

    def test_write_run_test_and_report_is_one_code_build_step(self):
        steps = self.plan("Write a small Python script that prints hello, run its test, and tell me if it passed")
        self.assertEqual([(s["specialist"], s["tool"]) for s in steps], [("software_engineer", "code.build")])
        self.assertEqual(steps[0]["args"]["spec"], "a Python script that prints hello")
        self.assertEqual(steps[0]["args"]["lang"], "python")
        self.assertIn("tell me if it passed", steps[0]["expect"])           # the absorbed parts stay visible in the plan

    def test_build_and_test_it(self):
        steps = self.plan("build a calculator app in python and test it")
        self.assertEqual([s["tool"] for s in steps], ["code.build"])
        self.assertEqual(steps[0]["args"]["spec"], "a calculator app in python")

    def test_each_build_gets_its_own_folder(self):
        a = offline.intent("write a python script that prints hello")["args"]["path"]
        b = offline.intent("create a new node app for tracking expenses")["args"]["path"]
        self.assertEqual((a, b), ("projects/prints-hello", "projects/tracking-expenses"))
        self.assertEqual(offline.intent("make a python app")["args"]["path"], "projects/new_python")

    def test_only_what_code_build_really_does_is_absorbed(self):
        # deploying or emailing is NOT something code.build does: that part must not vanish into it
        self.assertIsNone(self.plan("write a python script that prints hello and email it to my teacher"))
        steps = self.plan("write a python script that prints hello and tell me the time")
        self.assertEqual([s["tool"] for s in steps], ["code.build", "system.time"])
        self.assertEqual(steps[1]["depends_on"], [1])


class ProjectPlans(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def plan(self, q):
        return director.parser_plan(q, offline.intent, self.app.registry)

    def test_open_vs_code_and_my_project_is_one_step(self):
        for q in ("open vs code and open my website project", "open my website project in vs code"):
            steps = self.plan(q)
            self.assertEqual([(s["specialist"], s["tool"]) for s in steps], [("windows_operator", "project.open")], q)
            self.assertEqual(steps[0]["args"], {"name": "website", "app": "vs code"}, q)

    def test_project_words_need_my_or_the(self):
        self.assertEqual(offline.intent("open project settings")["tool"], "app.open")
        self.assertEqual(offline.intent("where is my website project"), {"tool": "project.find", "args": {"name": "website"}})

    def test_a_plain_app_open_with_its_own_arguments_is_not_folded(self):
        steps = director.parser_plan("open notepad and open my website project", offline.intent, self.app.registry)
        self.assertEqual(steps[0]["tool"], "project.open")                   # notepad is the app it opens in
        self.assertEqual(steps[0]["args"]["app"], "notepad")


class FindingProjects(PMCase):
    """Real folders in a temporary home; the Projects page table is the real SQLite schema."""

    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.uhome = Path(self.home) / "userhome"
        for rel in ("Documents/GitHub/my-website", "Documents/GitHub/website-v2-old", "source/repos/BudgetTracker",
                    "Documents/PakmanProjects/prints-hello", "Projects/school notes"):
            (self.uhome / rel).mkdir(parents=True)

    def test_exact_name_beats_partial_matches(self):
        found = projects.find("website", None, self.uhome)
        self.assertEqual([f["name"] for f in found], ["my-website"])

    def test_camel_case_and_spaces(self):
        self.assertEqual(projects.locate("budget tracker", None, self.uhome)["name"], "BudgetTracker")
        self.assertEqual(projects.locate("school notes", None, self.uhome)["name"], "school notes")

    def test_two_partial_matches_ask_which_one(self):
        (self.uhome / "Projects/website-new").mkdir()
        (self.uhome / "Documents/GitHub/my-website").rmdir()
        with self.assertRaises(LookupError) as e:
            projects.locate("website", None, self.uhome)
        self.assertIn("website-new", str(e.exception))
        self.assertIn("website-v2-old", str(e.exception))

    def test_unknown_project_lists_what_it_knows(self):
        with self.assertRaises(FileNotFoundError) as e:
            projects.locate("spaceship", None, self.uhome)
        self.assertIn("BudgetTracker", str(e.exception))

    def test_the_projects_page_folder_wins_and_comes_first(self):
        mine = self.uhome / "Desktop" / "client site"
        mine.mkdir(parents=True)
        self.app.db.script("CREATE TABLE IF NOT EXISTS project_folders(goal_id INTEGER PRIMARY KEY, path TEXT)")
        gid = self.app.goals.add("Client site")
        self.app.db.run("INSERT INTO project_folders(goal_id, path) VALUES(?, ?)", (gid, str(mine)))
        c = projects.candidates(self.app.db, self.uhome)
        self.assertEqual((c[0]["name"], c[0]["source"]), ("Client site", "Projects page"))
        self.assertEqual(projects.locate("client site", self.app.db, self.uhome)["path"], str(mine.resolve()))

    def test_open_uses_the_editor_or_explorer(self):
        calls = []                                    # recorders stand in for the Windows launch (os.startfile / Popen)
        out = projects.open_project("budget tracker", "vs code", None, self.uhome,
                                    open_with=lambda p, a: calls.append(("with", p, a)), open_path=lambda p: calls.append(("path", p)))
        self.assertEqual(calls[-1], ("with", str((self.uhome / "source/repos/BudgetTracker").resolve()), "vs code"))
        self.assertIn("in vs code", out)
        projects.open_project("budget tracker", "", None, self.uhome, open_path=lambda p: calls.append(("path", p)))
        self.assertEqual(calls[-1][0], "path")

    def test_verifier_needs_a_window_showing_the_folder(self):
        v = Verifier(sleep=lambda s: None)
        out = r"Opened project BudgetTracker (C:\Users\me\source\repos\BudgetTracker) in vs code."
        v.titles = lambda: ["README.md - BudgetTracker - Visual Studio Code"]
        self.assertTrue(v.check("project.open", {"name": "budget tracker"}, out)[0])
        v.titles = lambda: ["Untitled - Notepad"]
        ok, why = v.check("project.open", {"name": "budget tracker"}, out)
        self.assertFalse(ok)
        self.assertIn("budgettracker", why)


class BatchLauncherGuard(PMCase):
    def test_cmd_launchers_refuse_cmd_metacharacters(self):
        from pacman_ai.winapp import desktop_win
        if os.name != "nt":
            self.skipTest("desktop_win.open_app needs Windows (the guard runs before anything is launched there)")
        orig = desktop_win.resolve_app
        desktop_win.resolve_app = lambda n: ("exe", r"C:\Program Files\Microsoft VS Code\bin\code.cmd")
        try:
            with self.assertRaises(ValueError):
                desktop_win.open_app("vs code", r"C:\Users\me\R&D")
        finally:
            desktop_win.resolve_app = orig

    def test_open_with_passes_a_spaced_path_as_one_argument(self):
        got = []
        from pacman_ai.computer import desk
        orig = desk.open_app
        desk.open_app = lambda app, args="": got.append((app, args)) or "ok"
        try:
            d = Path(self.home) / "Jo Smith" / "site"
            d.mkdir(parents=True)
            desk.open_with(str(d), "vs code")
        finally:
            desk.open_app = orig
        self.assertEqual(got, [("vs code", str(d))])                      # not "'...'" - Windows doesn't quote with '

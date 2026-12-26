"""Mission recovery: a step that needs the user to choose ('which project?', 'did you mean spotify?') WAITS for an answer instead
of failing the mission. Real runtime, registry, scopes, Guardian and grants; the tools are recording FAKES (labelled) except the
project tests, which use the real project.open tool on real folders with only the Windows launch replaced by a recorder."""
import os
from pathlib import Path
from unittest import mock

from base import PMCase
from pacman_ai.core import orchestrator
from pacman_ai.core.actions import needs_choice
from pacman_ai.ext.registry import Tool


class MissionQuestions(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.rt = self.app.opmissions
        self.rt.backoff_base = 0.01
        self.calls = []

        def open_app(name, args=""):                       # FAKE app.open: knows only the two offered apps
            self.calls.append(name)
            if name not in ("spotify", "spotify widget"):
                raise needs_choice(FileNotFoundError, f"couldn't find an app called '{name}'. Did you mean one of these?", "name",
                                   ["spotify", "spotify widget"])
            return "launched spotify"
        self.app.registry.register(Tool("app.open", "FAKE open", {"name": "app", "args?": "a"}, open_app, 1, "test"))
        # The FAKE launches nothing, so on Windows the REAL post-check (tasklist) rightly finds no Spotify and fails the step
        # (CI-Windows run 50755488782). These tests are about the question flow, so that one check is taken out here.
        self.app.orchestrator.verifier.checks.pop("app.open", None)
        self.app.registry.register(Tool("app.windows", "FAKE windows", {}, lambda: self.calls.append("windows") or "Spotify", 0, "test"))

    def mission(self):
        return self.rt.create("open spotfy then list windows", [
            {"tool": "app.open", "args": {"name": "spotfy"}, "specialist": "windows_operator"},
            {"tool": "app.windows", "args": {}, "specialist": "windows_operator", "depends_on": [1]}],
            specialist="windows_operator", interactive=False, start=True)

    def test_a_choice_blocks_the_mission_instead_of_failing_it(self):
        mid = self.mission()
        self.assertEqual(self.rt.wait(mid, 20), "blocked")
        s1, s2 = self.rt.get(mid)["steps"]
        self.assertEqual((s1["status"], s2["status"]), ("needs_answer", "pending"))      # the dependent step waits, it isn't skipped
        self.assertEqual(s1["question"]["options"], ["spotify", "spotify widget"])
        self.assertIn("waiting for your answer", self.rt._report(mid))
        self.assertIn("waiting for your answer on step 1", self.rt.start(mid))              # resume alone doesn't guess
        self.assertEqual(self.calls, ["spotfy"])

    def test_the_answer_changes_only_that_argument_and_the_mission_finishes(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.assertIn("Pick one of", self.rt.answer(mid, 1, "chrome"))                   # not an offered option: refused
        self.rt.answer(mid, 1, "1")
        self.assertEqual(self.rt.wait(mid, 20), "completed")
        self.assertEqual(self.calls, ["spotfy", "spotify", "windows"])
        ev = [j["event"] for j in self.rt.journal(mid)]
        self.assertIn("needs_answer", ev)
        self.assertIn("answered", ev)

    def test_a_short_reply_in_chat_answers_the_one_recent_question(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.assertIsNone(self.rt.command("what's the weather like in toronto tomorrow afternoon"))   # ordinary chat
        self.assertIsNotNone(self.rt.command("the first one"))
        self.assertEqual(self.rt.wait(mid, 20), "completed")

    def test_a_reply_that_names_no_single_option_is_left_to_chat(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        self.assertIsNone(self.rt.command("spotify"))            # both options contain 'spotify': unclear, so no guess
        self.assertIsNone(self.rt.command("hello"))
        self.assertEqual(self.rt.get(mid)["steps"][0]["status"], "needs_answer")

    def test_a_changed_target_needs_its_own_approval(self):
        def risky(name):                                          # FAKE risk-3 tool: always asks
            self.calls.append(("risky", name))
            if name == "a":
                raise needs_choice(LookupError, "which one?", "name", ["b", "c"])
            return "ok"
        self.app.registry.register(Tool("app.close", "FAKE close", {"name": "n"}, risky, 3, "test"))
        mid = self.rt.create("close a", [{"tool": "app.close", "args": {"name": "a"}, "specialist": "windows_operator"}],
                             specialist="windows_operator", interactive=False, start=True)
        self.assertEqual(self.rt.wait(mid, 20), "awaiting_approval")
        self.rt.approve(mid, 1, by="user (test)")                 # approved for name=a only
        self.assertEqual(self.rt.wait(mid, 20), "blocked")
        self.rt.answer(mid, 1, "2")
        self.assertEqual(self.rt.wait(mid, 20), "awaiting_approval")   # name=c is a different action: the old approval can't run it
        self.assertNotIn(("risky", "c"), self.calls)

    def test_the_model_cannot_answer_for_you(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        orchestrator._set_turn("", "user")
        out = self.app.registry.get("op.answer").fn(id=str(mid))
        self.assertIn("only take that answer from your own words", out)
        orchestrator._set_turn("go with the spotify widget one", "user")
        self.app.registry.get("op.answer").fn(id=str(mid))
        self.assertEqual(self.rt.wait(mid, 20), "completed")
        self.assertEqual(self.calls[1], "spotify widget")


class PickFromWords(PMCase):
    def test_ordinals_numbers_and_unique_words(self):
        labels = ["my-website - C:\\a\\my-website", "website-new - C:\\b\\website-new", "BudgetTracker - C:\\c\\BudgetTracker"]
        p = orchestrator.pick_from_words
        self.assertEqual(p("the second one", labels), 1)
        self.assertEqual(p("3", labels), 2)
        self.assertEqual(p("the new one", labels), 1)
        self.assertEqual(p("budgettracker", labels), 2)
        self.assertIsNone(p("website", labels))                 # two options share it
        self.assertIsNone(p("1 or 2", labels))


class ProjectQuestion(PMCase):
    """The real project.open tool: two folders match, the mission asks, the answer opens the chosen one."""

    def test_two_matching_projects_ask_then_open_the_chosen_folder(self):
        app = self.make_app()
        home = Path(self.home) / "userhome"
        for rel in ("Documents/GitHub/website-old", "Projects/website-new"):
            (home / rel).mkdir(parents=True)
        opened = []
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}), \
                mock.patch("pacman_ai.computer.desk.open_with", lambda p, a: opened.append((p, a))):   # recorder for the launch
            app.orchestrator.verifier.titles = lambda: ["website-new - Visual Studio Code"] if opened else []
            rt = app.opmissions
            mid = rt.create("open my website project in vs code",
                            [{"tool": "project.open", "args": {"name": "website", "app": "vs code"}, "specialist": "windows_operator"}],
                            specialist="windows_operator", interactive=False, start=True)
            self.assertEqual(rt.wait(mid, 20), "blocked")
            q = rt.get(mid)["steps"][0]["question"]
            self.assertEqual(len(q["options"]), 2)
            self.assertIsNotNone(rt.command("the new one"))
            self.assertEqual(rt.wait(mid, 20), "completed")
        self.assertEqual(opened, [(str((home / "Projects/website-new").resolve()), "vs code")])
        self.assertEqual(rt.get(mid)["steps"][0]["verification"]["status"], "passed")       # a window showing the folder was seen


class ActionTrace(PMCase):
    """Blueprint 90/128: the action trace reads the real mission journal in plain words and shows no raw argument values."""
    def test_trace_of_a_real_mission(self):
        app = self.make_app()
        rt = app.opmissions
        mid = rt.create("check the PC", [{"tool": "system.info", "args": {}, "specialist": "intelligence_analyst"},
                                         {"tool": "memory.search", "args": {"query": "SECRET-TITLE-123"}, "specialist": "memory_context"}],
                        specialist="intelligence_analyst", interactive=False, start=True)
        rt.wait(mid, 20)
        lines = [(x["step"], x["what"]) for x in rt.trace(mid)]
        whats = [w for _s, w in lines]
        self.assertTrue(whats[0].startswith("mission created: check the PC (2 step(s))"))
        self.assertIn((1, "started system.info (attempt 1)"), lines)
        self.assertTrue(any(s == 1 and w.startswith("done - verification") for s, w in lines))
        self.assertNotIn("SECRET-TITLE-123", "\n".join(whats))               # argument values never appear

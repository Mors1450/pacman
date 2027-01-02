"""Coding-agent discipline (blueprint 202, 206, 210, 211, 214): project notes are read first, an existing project's tests run
BEFORE any change (the model sees real failures; all-green means nothing to fix), unchanged files aren't rewritten, the tests are
not re-run when the model changed nothing, failing tests are re-run first then the whole suite, and the end compares before/after.
Model replies are SCRIPTED (labelled fakes); the tests and the sandbox runs are real."""
import json
from pathlib import Path

from base import PMCase
from pacman_ai.dev import codeagent
from pacman_ai.dev.codeagent import failing_tests, snapshot

TEST = ("import sys, unittest\nsys.path.insert(0, '.')\nfrom calc import add, sub\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n    def test_sub(self):\n        self.assertEqual(sub(5, 3), 2)\n")
GOOD = "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n"
BAD_SUB = "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a + b\n"
BAD_ADD = "def add(a, b):\n    return a * b\n\ndef sub(a, b):\n    return a - b\n"


class Discipline(PMCase):
    def project(self, calc):
        root = Path(self.home) / "Documents" / "PakmanProjects" / "calcproj"
        (root / "tests").mkdir(parents=True)
        (root / "calc.py").write_text(calc, encoding="utf-8")
        (root / "tests" / "test_calc.py").write_text(TEST, encoding="utf-8")
        return root

    def test_notes_come_first_even_when_the_folder_is_big(self):
        root = Path(self.home) / "big"
        root.mkdir()
        for i in range(40):
            (root / f"a{i:02}.py").write_text("x = 1\n" * 100, encoding="utf-8")
        (root / "README.md").write_text("Use tabs. Run tests with pytest.", encoding="utf-8")
        snap = snapshot(root, limit=3000)
        self.assertTrue(snap.startswith("--- README.md ---\nUse tabs."))
        self.assertEqual(snap.count("README.md"), 1)

    def test_a_green_project_is_left_alone_without_asking_the_model(self):
        app = self.make_app()
        root = self.project(GOOD)
        b = self.script(app, [])
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("already pass - nothing to fix", out)
        self.assertEqual(b.seen, [])
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), GOOD)

    def test_the_model_sees_the_real_failure_first_and_the_end_compares(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        b = self.script(app, [{"files": {"calc.py": GOOD, "tests/test_calc.py": TEST}, "notes": "fixed sub"}])
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("TEST RESULT BEFORE ANY CHANGE", b.seen[0])
        self.assertIn("test_sub", b.seen[0])                           # the real failing test, not a guess
        self.assertIn("Built it in 1 round(s)", out)
        self.assertIn("Before the change the tests failed", out)
        self.assertNotIn("test_calc.py", out.split("round 1: wrote ")[1].split("->")[0])    # the unchanged test file wasn't rewritten
        self.assertFalse(app.backups.file_versions(root / "tests" / "test_calc.py"))

    def test_no_change_means_no_rerun_and_an_honest_stop(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        reply = {"files": {"calc.py": BAD_ADD}, "notes": "try"}
        self.script(app, [reply, reply, reply])
        runs = []
        real = app.code_agent._run
        app.code_agent._run = lambda *a: runs.append(a[1]) or real(*a)
        out = app.code_agent.run("fix it", str(root), rounds=4, fix_only=True)
        self.assertIn("returned no changes, so the tests were not re-run", out)
        self.assertIn("couldn't get all tests passing in 2 round(s)", out)
        self.assertEqual(len(runs), 2)                                  # baseline + round 1, nothing for the identical round 2
        if codeagent.testrunner.detect(root)[0] == "pytest":            # per-test names come from pytest's summary
            self.assertIn("test_add", out.split("Newly failing:")[1])
            self.assertIn("Fixed: tests/test_calc.py::T::test_sub", out)

    def test_failed_tests_rerun_first_then_the_whole_suite(self):
        try:
            import pytest  # noqa: F401
        except ImportError:
            self.skipTest("targeted re-runs need pytest")
        app = self.make_app()
        root = self.project(BAD_SUB)
        self.script(app, [{"files": {"calc.py": BAD_ADD + "\n"}}, {"files": {"calc.py": GOOD}}])
        runs = []
        real = app.code_agent._run
        app.code_agent._run = lambda *a: runs.append(list(a[1])) or real(*a)
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("Built it in 2 round(s)", out)
        targeted = [r for r in runs if any("::" in x for x in r)]
        self.assertEqual(len(targeted), 1)
        self.assertTrue(targeted[0][-1].endswith("test_calc.py::T::test_add"))
        self.assertFalse(any("::" in x for x in runs[-1]))               # the pass is only counted after the WHOLE suite ran

    def test_failing_ids_are_read_from_pytest_summary(self):
        out = "FAILED tests/test_calc.py::T::test_add - AssertionError: 6 != 5\nERROR tests/test_x.py\n1 failed"
        self.assertEqual(failing_tests(out), {"tests/test_calc.py::T::test_add", "tests/test_x.py"})


class OverlappingEdits(PMCase):
    """Blueprint 227: a file edited on disk while the model was working is never overwritten. The edit is SIMULATED by the
    scripted model's reply hook (labelled); the files, change set and refusal are real."""
    def test_an_edit_made_while_the_model_thinks_stops_the_job(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "calcproj"
        (root / "tests").mkdir(parents=True)
        (root / "calc.py").write_text(BAD_SUB, encoding="utf-8")
        (root / "tests" / "test_calc.py").write_text(TEST, encoding="utf-8")
        b = self.script(app, [{"files": {"calc.py": GOOD}}])
        real = b.complete

        def user_edits_meanwhile(*a, **k):                              # SIMULATED: you save calc.py while the model works
            (root / "calc.py").write_text("# my own fix in progress\n" + BAD_SUB, encoding="utf-8")
            return real(*a, **k)
        b.complete = user_edits_meanwhile
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("I stopped before round 1: calc.py changed on disk", out)
        self.assertIn("didn't overwrite anything", out)
        self.assertTrue((root / "calc.py").read_text(encoding="utf-8").startswith("# my own fix in progress"))

    def test_files_the_job_wrote_itself_are_not_conflicts(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "fresh"
        self.script(app, [{"files": {"calc.py": BAD_SUB, "tests/test_calc.py": TEST}}, {"files": {"calc.py": GOOD}}])
        out = app.code_agent.run("write add and sub", str(root))
        self.assertIn("Built it in 2 round(s)", out)


class PlanFirst(PMCase):
    """Blueprint 205: the model's plan and acceptance criteria (written before its code) come back with the result; a model
    that gives none is named as such. Model replies are SCRIPTED (labelled)."""
    def test_plan_and_criteria_are_reported(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "planned"
        self.script(app, [{"plan": ["add calc.add", "test it"], "acceptance": ["add(2, 3) == 5"],
                           "files": {"calc.py": GOOD, "tests/test_calc.py": TEST}}])
        out = app.code_agent.run("add and sub", str(root))
        self.assertIn("Plan: add calc.add; test it", out)
        self.assertIn("Done when: add(2, 3) == 5", out)
        root2 = Path(self.home) / "Documents" / "PakmanProjects" / "unplanned"
        self.script(app, [{"files": {"calc.py": GOOD, "tests/test_calc.py": TEST}}])
        self.assertIn("gave no plan or acceptance criteria", app.code_agent.run("add and sub", str(root2)))


class EmergencyStop(PMCase):
    """Emergency Stop ends a running code job before its next round (the real Guardian; the model is SCRIPTED)."""
    def test_estop_between_rounds(self):
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "stopme"
        b = self.script(app, [{"files": {"calc.py": BAD_SUB, "tests/test_calc.py": TEST}}, {"files": {"calc.py": GOOD}}])
        real = b.complete

        def second_call_triggers_estop(*a, **k):                      # SIMULATED: you press Emergency Stop while it thinks
            out = real(*a, **k)
            if len(b.seen) == 2:
                app.guardian.emergency_stop("test")
            return out
        b.complete = second_call_triggers_estop
        try:
            out = app.code_agent.run("add and sub", str(root))
        finally:
            app.guardian.resume()
        self.assertIn("Stopped before round 2: Emergency Stop is on", out)
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), BAD_SUB)   # round 2's fix was never written


class OneJobPerProject(PMCase):
    """Blueprint 226: two code jobs never change the same project at once. The second is refused while the first runs; the
    model is SCRIPTED and the first job is held mid-call (labelled)."""
    def test_second_job_on_the_same_folder_is_refused(self):
        import threading
        from pacman_ai.dev import codeagent
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "shared"
        b = self.script(app, [{"files": {"calc.py": GOOD, "tests/test_calc.py": TEST}}])
        real, inside, release = b.complete, threading.Event(), threading.Event()

        def held(*a, **k):                                             # the first job waits here, as a slow model would
            inside.set()
            release.wait(10)
            return real(*a, **k)
        b.complete = held
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("first", app.code_agent.run("add and sub", str(root))))
        t.start()
        self.assertTrue(inside.wait(10))
        self.assertIn("shared", " ".join(codeagent.busy_projects()))
        with self.assertRaises(RuntimeError) as e:
            app.code_agent.run("something else", str(root))
        self.assertIn("another code job is already changing shared", str(e.exception))
        release.set()
        t.join(30)
        self.assertIn("Built it", out["first"])
        self.assertEqual(codeagent.busy_projects(), {})                # the folder is free again


class StopFromDashboard(PMCase):
    """Blueprint 198: 'stop running jobs' ends a running code job before its next round (model SCRIPTED and held, labelled)."""
    def test_stop_request_ends_the_job_before_round_two(self):
        import threading
        from pacman_ai.dev import codeagent
        app = self.make_app()
        root = Path(self.home) / "Documents" / "PakmanProjects" / "stoppable"
        b = self.script(app, [{"files": {"calc.py": BAD_SUB, "tests/test_calc.py": TEST}}, {"files": {"calc.py": GOOD}}])
        real, second = b.complete, threading.Event()

        def ask(*a, **k):
            out = real(*a, **k)
            if len(b.seen) == 2:
                self.assertIn("Asked 1 code job", codeagent.request_stop(""))   # pressed while the model writes the fix
            return out
        b.complete = ask
        out = app.code_agent.run("add and sub", str(root))
        self.assertIn("Stopped before round 2: you asked it to stop", out)
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), BAD_SUB)
        self.assertEqual(codeagent.request_stop(""), "No code job is running.")


class ShowsWhatChanged(Discipline):
    """Owner priority 4: every code job ends with exactly what changed - a unified diff of each file (scripted model reply)."""
    test_notes_come_first_even_when_the_folder_is_big = None
    test_a_green_project_is_left_alone_without_asking_the_model = None
    test_the_model_sees_the_real_failure_first_and_the_end_compares = None
    test_no_change_means_no_rerun_and_an_honest_stop = None
    test_failed_tests_rerun_first_then_the_whole_suite = None
    test_failing_ids_are_read_from_pytest_summary = None

    def test_report_and_code_diff_show_the_exact_lines(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        self.script(app, [{"files": {"calc.py": GOOD, "notes.md": "sub fixed\n"}, "notes": "fixed sub"}])
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("WHAT CHANGED (diff):", out)
        self.assertIn("--- a/calc.py", out)
        self.assertIn("-    return a + b", out)                          # the wrong line, removed
        self.assertIn("+    return a - b", out)                          # the right line, added
        self.assertIn("+++ b/notes.md", out)                              # a new file, in full
        self.assertIn("--- /dev/null", out)
        d = app.registry.get("code.diff").fn()
        self.assertRegex(d, r"2 file\(s\), \+\d+ -1 lines")                 # how much changed, counted
        self.assertIn("calc.py", d)
        from pacman_ai.core import offline
        self.assertEqual(offline.intent("show me the diff")["tool"], "code.diff")


class KeepsTheTests(Discipline):
    """Owner priority 4: 'make the failing tests pass' means fix the CODE. A model that rewrites the existing tests to pass is
    refused (nothing written that round) and told to fix the code; only when you ask for the tests to change may it touch them.
    Scripted model replies (labelled fakes); the tests run for real."""
    test_notes_come_first_even_when_the_folder_is_big = None
    test_a_green_project_is_left_alone_without_asking_the_model = None
    test_the_model_sees_the_real_failure_first_and_the_end_compares = None
    test_no_change_means_no_rerun_and_an_honest_stop = None
    test_failed_tests_rerun_first_then_the_whole_suite = None
    test_failing_ids_are_read_from_pytest_summary = None

    CHEAT = TEST.replace("self.assertEqual(sub(5, 3), 2)", "self.assertTrue(True)")

    def test_a_rewritten_test_is_refused_then_the_code_is_fixed(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        b = self.script(app, [{"files": {"tests/test_calc.py": self.CHEAT}, "notes": "made it pass"},
                              {"files": {"calc.py": GOOD}, "notes": "fixed sub"}])
        out = app.code_agent.run("make the failing tests pass", str(root), fix_only=True)
        self.assertIn("round 1: the model tried to change the existing tests (tests/test_calc.py) - refused", out)
        self.assertIn("You may NOT change the existing tests", b.seen[1])
        self.assertIn("Built it in 2 round(s)", out)
        self.assertIn("The existing tests were kept exactly as they were.", out)
        self.assertEqual((root / "tests" / "test_calc.py").read_text(encoding="utf-8"), TEST)   # never weakened
        self.assertNotIn("test_calc.py", out.split("WHAT CHANGED (diff):")[1].split("code.undo")[0])

    def test_a_model_that_only_cheats_ends_honestly_failed(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        self.script(app, [{"files": {"tests/test_calc.py": self.CHEAT}}, {"files": {"tests/test_calc.py": self.CHEAT}}])
        out = app.code_agent.run("fix it", str(root), rounds=2, fix_only=True)
        self.assertIn("I couldn't get all tests passing", out)
        self.assertEqual((root / "tests" / "test_calc.py").read_text(encoding="utf-8"), TEST)

    def test_new_tests_may_be_added_and_asked_for_edits_are_allowed(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        extra = "import unittest\nclass E(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 1)\n"
        self.script(app, [{"files": {"calc.py": GOOD, "tests/test_extra.py": extra}}])
        self.assertIn("Built it in 1 round(s)", app.code_agent.run("fix it", str(root), fix_only=True))
        self.assertTrue(codeagent.tests_may_change("update the test for the new sub behaviour"))
        self.assertTrue(codeagent.tests_may_change("the test is wrong, fix sub"))
        self.assertFalse(codeagent.tests_may_change("make the failing tests pass"))
        self.assertFalse(codeagent.tests_may_change("fix the bug the tests show"))

    def test_code_and_a_rewritten_test_together_keeps_the_code_only(self):
        # measured on CI: small models re-send the test files with their fix; the fix is kept, their test edits are not
        app = self.make_app()
        root = self.project(BAD_SUB)
        b = self.script(app, [{"files": {"calc.py": GOOD, "tests/test_calc.py": self.CHEAT}}])
        out = app.code_agent.run("fix the bug", str(root), fix_only=True)
        self.assertIn("may NOT be changed", b.seen[0])                                   # told up front
        self.assertIn("round 1: wrote calc.py (left out its edits to the existing tests: tests/test_calc.py) -> tests PASSED", out)
        self.assertEqual((root / "tests" / "test_calc.py").read_text(encoding="utf-8"), TEST)
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), GOOD)


class SmallModelReplies(Discipline):
    """Measured on CI (qwen2.5:3b): one malformed reply ended the whole job. The shapes small models send are accepted, and a
    reply that can't be used is asked for once more with the exact shape - a second bad one fails honestly (scripted replies)."""
    test_notes_come_first_even_when_the_folder_is_big = None
    test_a_green_project_is_left_alone_without_asking_the_model = None
    test_the_model_sees_the_real_failure_first_and_the_end_compares = None
    test_no_change_means_no_rerun_and_an_honest_stop = None
    test_failed_tests_rerun_first_then_the_whole_suite = None
    test_failing_ids_are_read_from_pytest_summary = None

    def test_shapes(self):
        n = codeagent.normalize_reply
        self.assertEqual(n({"files": [{"path": "a.py", "content": "x"}], "notes": "n"}), {"files": {"a.py": "x"}, "notes": "n"})
        self.assertEqual(n([{"name": "a.py", "code": "x"}]), {"files": {"a.py": "x"}})
        self.assertEqual(n({"calc.py": "def add(a, b):\n    return a + b\n"})["files"], {"calc.py": "def add(a, b):\n    return a + b\n"})
        self.assertIsNone(n({"notes": "I fixed it"}))
        self.assertEqual(n({"files": {"a.py": "x = '\ud800'"}})["files"]["a.py"], "x = '\ufffd'")   # savable as UTF-8
        self.assertIsNone(n(None))

    def test_a_bad_reply_is_asked_for_again_once(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        b = self.script(app, ["Sure! Here is the fix: change - to +", {"files": [{"path": "calc.py", "content": GOOD}]}])
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("Built it in 1 round(s)", out)
        self.assertIn("Reply with ONLY one JSON object", str(b.seen[1]))

    def test_two_bad_replies_fail_honestly(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        self.script(app, ["no idea", "still no idea"])
        with self.assertRaises(RuntimeError) as e:
            app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("asked twice", str(e.exception))
        self.assertEqual((root / "calc.py").read_text(encoding="utf-8"), BAD_SUB)


class ModelPaths(Discipline):
    """Measured on CI (qwen2.5:3b): a pytest id 'tests/test_calc.py::T::test_add' as a file name crashed the job on Windows;
    and ':' in a Windows name would have written a hidden NTFS stream. Pytest ids are read as their file; anything else invalid
    refuses that round (nothing written) and the model is asked again (scripted replies)."""
    test_notes_come_first_even_when_the_folder_is_big = None
    test_a_green_project_is_left_alone_without_asking_the_model = None
    test_the_model_sees_the_real_failure_first_and_the_end_compares = None
    test_no_change_means_no_rerun_and_an_honest_stop = None
    test_failed_tests_rerun_first_then_the_whole_suite = None
    test_failing_ids_are_read_from_pytest_summary = None

    def test_names(self):
        root = Path(self.home)
        self.assertEqual(codeagent.clean_rel("tests/test_calc.py::T::test_add"), "tests/test_calc.py")
        self.assertEqual(codeagent.clean_rel("./src/a.py"), "src/a.py")
        for bad in ("calc.py:hidden", "a<b>.py", "CON", "nul.txt", "dir./a.py", "a.py ", "what?.py", "bad\ud800.py"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    codeagent.safe_target(root, bad)
        self.assertEqual(codeagent.safe_target(root, "src/app.py"), (root / "src" / "app.py").resolve())

    def test_a_pytest_id_and_a_bad_name_never_crash_the_job(self):
        app = self.make_app()
        root = self.project(BAD_SUB)
        b = self.script(app, [{"files": {"calc.py:stream": GOOD}},
                              {"files": {"tests/test_calc.py::T::test_sub": self.CHEAT if hasattr(self, "CHEAT") else TEST, "calc.py": GOOD}}])
        out = app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertIn("round 1: refused the model's files (not a valid Windows file name", out)
        self.assertIn("no '::'", b.seen[1])
        self.assertIn("Built it in 2 round(s)", out)
        self.assertEqual((root / "tests" / "test_calc.py").read_text(encoding="utf-8"), TEST)
        self.assertEqual(sorted(p.name for p in root.iterdir() if p.is_file()), ["calc.py"])


class ReplyBudget(Discipline):
    """Fixing a small project asks for a reply sized to it (a looping small model stops early); a new build keeps the full budget."""
    test_notes_come_first_even_when_the_folder_is_big = None
    test_a_green_project_is_left_alone_without_asking_the_model = None
    test_the_model_sees_the_real_failure_first_and_the_end_compares = None
    test_no_change_means_no_rerun_and_an_honest_stop = None
    test_failed_tests_rerun_first_then_the_whole_suite = None
    test_failing_ids_are_read_from_pytest_summary = None

    def test_budget(self):
        from unittest import mock
        app = self.make_app()
        root = self.project(BAD_SUB)
        self.script(app, [{"files": {"calc.py": GOOD}}])
        seen = []
        real = app.router.complete
        with mock.patch.object(app.router, "complete", lambda *a, **k: (seen.append(k.get("max_tokens")), real(*a, **k))[1]):
            app.code_agent.run("fix it", str(root), fix_only=True)
        self.assertTrue(seen and all(1500 <= n < 6000 for n in seen), seen)

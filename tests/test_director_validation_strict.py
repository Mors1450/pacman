import json
from types import SimpleNamespace

from base import PMCase
from pacman_ai.core import director


class StrictDirectorPlanValidation(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()

    def validate(self, steps):
        comp = SimpleNamespace(backend="ollama", text=json.dumps({"steps": steps}))
        return director._validate(comp, self.app.registry)

    def test_valid_role_scoped_plan_keeps_earlier_dependencies(self):
        steps, problem = self.validate([
            {"role": "research_agent", "tool": "weather.get", "args": {"when": "today"}},
            {"role": "software_engineer", "task": "write a short summary", "depends_on": [1]},
        ])
        self.assertEqual(problem, "")
        self.assertEqual([s["specialist"] for s in steps], ["research_agent", "software_engineer"])
        self.assertEqual(steps[1]["depends_on"], [1])
        self.assertEqual(steps[1]["kind"], "delegate")

    def test_forward_and_self_dependencies_are_rejected(self):
        for dep in (1, 2):
            with self.subTest(dep=dep):
                steps, problem = self.validate([
                    {"role": "research_agent", "tool": "weather.get", "args": {"when": "today"}, "depends_on": [dep]}
                ])
                self.assertIsNone(steps)
                self.assertIn("must refer to an earlier step", problem)

    def test_duplicate_and_malformed_dependencies_are_rejected_not_dropped(self):
        for deps, expected in (([1, 1], "duplicated"), ("1", "must be a list"), ([True], "positive step numbers"), ([0], "earlier step")):
            with self.subTest(deps=deps):
                steps, problem = self.validate([
                    {"role": "research_agent", "tool": "weather.get", "args": {"when": "today"}},
                    {"role": "research_agent", "tool": "weather.get", "args": {"when": "tomorrow"}, "depends_on": deps},
                ])
                self.assertIsNone(steps)
                self.assertIn(expected, problem)

    def test_non_object_args_and_missing_or_unknown_arguments_are_rejected(self):
        cases = [
            ({"role": "research_agent", "tool": "weather.get", "args": "today"}, "must be an object"),
            ({"role": "windows_operator", "tool": "app.open", "args": {}}, "missing arguments"),
            ({"role": "research_agent", "tool": "weather.get", "args": {"when": "today", "not_a_parameter": "x"}}, "unknown arguments"),
        ]
        for step, expected in cases:
            with self.subTest(expected=expected):
                steps, problem = self.validate([step])
                self.assertIsNone(steps)
                self.assertIn(expected, problem)

    def test_a_step_cannot_silently_discard_a_tool_or_delegated_task(self):
        steps, problem = self.validate([
            {"role": "research_agent", "tool": "weather.get", "args": {"when": "today"},
             "task": "also search for Python release notes"}
        ])
        self.assertIsNone(steps)
        self.assertIn("choose either a tool or a delegated task, not both", problem)

    def test_plans_over_eight_steps_are_rejected_instead_of_truncated(self):
        steps, problem = self.validate([
            {"role": "research_agent", "task": f"research item {i}"} for i in range(9)
        ])
        self.assertIsNone(steps)
        self.assertIn("more than 8 steps", problem)

    def test_non_list_dependency_and_invalid_role_are_refused(self):
        steps, problem = self.validate([
            {"role": "not_a_role", "task": "do something"}
        ])
        self.assertIsNone(steps)
        self.assertIn("is not a team role", problem)


if __name__ == "__main__":
    import unittest
    unittest.main()


class BuildAbsorbsItsTests(PMCase):
    """Measured (qwen2.5:3b, CI run 51536182516): code.build then dev.test with no folder. code.build already runs its tests."""
    def validate(self, steps):
        app = self.make_app()
        return director._validate(SimpleNamespace(backend="ollama", text=json.dumps({"steps": steps})), app.registry)

    def test_a_folderless_test_step_after_a_build_folds_into_it_and_later_steps_renumber(self):
        steps, problem = self.validate([
            {"tool": "code.build", "args": {"spec": "a python script that prints hello"}},
            {"tool": "dev.test", "args": {}, "depends_on": [1]},
            {"tool": "system.info", "args": {}, "depends_on": [2]},
        ])
        self.assertEqual(problem, "", problem)
        self.assertEqual([s["tool"] for s in steps], ["code.build", "system.info"])
        self.assertEqual(steps[1]["depends_on"], [1])

    def test_without_a_build_it_is_still_a_missing_folder(self):
        steps, problem = self.validate([{"tool": "dev.test", "args": {}}])
        self.assertIsNone(steps)
        self.assertIn("missing arguments: path", problem)


class AnalystFirstPolicy(PMCase):
    def test_health_reads_go_to_the_analyst_even_when_the_model_names_the_operator(self):
        app = self.make_app()
        comp = SimpleNamespace(backend="ollama", text=json.dumps({"steps": [
            {"role": "windows_operator", "tool": "system.info", "args": {}},
            {"role": "windows_operator", "tool": "app.windows", "args": {}}]}))
        steps, problem = director._validate(comp, app.registry)
        self.assertEqual(problem, "")
        self.assertEqual([s["specialist"] for s in steps], ["intelligence_analyst", "windows_operator"])


class DuplicateReads(PMCase):
    def test_the_same_read_twice_folds_into_one_and_changes_never_fold(self):
        app = self.make_app()
        comp = SimpleNamespace(backend="ollama", text=json.dumps({"steps": [
            {"tool": "storage.drives", "args": {}}, {"tool": "storage.drives", "args": {}},
            {"tool": "system.info", "args": {}, "depends_on": [2]}]}))
        steps, problem = director._validate(comp, app.registry)
        self.assertEqual(problem, "")
        self.assertEqual([s["tool"] for s in steps], ["storage.drives", "system.info"])
        self.assertEqual(steps[1]["depends_on"], [1])
        comp = SimpleNamespace(backend="ollama", text=json.dumps({"steps": [
            {"tool": "app.open", "args": {"name": "notepad"}}, {"tool": "app.open", "args": {"name": "notepad"}}]}))
        steps, problem = director._validate(comp, app.registry, "open notepad twice")
        self.assertEqual(problem, "")
        self.assertEqual(len(steps), 2)                                         # a change may be meant twice: kept


class ConstraintClauses(PMCase):
    def test_only_a_separated_closing_dont_is_a_constraint(self):
        from pacman_ai.core.director import NOT_CLAUSE
        self.assertEqual(NOT_CLAUSE.sub("", "Check whether my firewall is on - don't change anything"), "Check whether my firewall is on")
        self.assertEqual(NOT_CLAUSE.sub("", "read my email but don't reply"), "read my email")
        for keep in ("turn on do not disturb", "remind me to never skip breakfast"):
            self.assertEqual(NOT_CLAUSE.sub("", keep), keep)

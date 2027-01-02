"""Blueprint 257: retry and reassign. Retry = a NEW linked mission for the failed/skipped steps (the finished record never
changes); reassign = a not-yet-started step changes hands, only to a role that has the tool. Tools are recording FAKES; the
runtime, scopes, Guardian and grants are real."""
import json

from base import PMCase
from pacman_ai.ext.registry import Tool


class RetryAndReassign(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.calls, self.fail_first = [], {"weather.get": 1}
        self.app.opmissions.backoff_base = 0.01

        def weather(when=""):
            self.calls.append("weather")
            if self.fail_first.get("weather.get", 0) > 0:
                self.fail_first["weather.get"] -= 1
                raise RuntimeError("FAKE: the forecast service said no")
            return "sunny"
        self.app.registry.register(Tool("weather.get", "FAKE weather", {"when?": "w"}, weather, 0, "test"))
        self.app.registry.register(Tool("app.windows", "FAKE windows", {}, lambda: self.calls.append("windows") or "Notepad", 0, "test"))
        self.rt = self.app.opmissions

    def mission(self, start=True):
        return self.rt.create("weather then windows", [
            {"tool": "weather.get", "args": {}, "specialist": "research_agent"},
            {"tool": "app.windows", "args": {}, "specialist": "windows_operator", "depends_on": [1]}],
            specialist="windows_operator", interactive=False, start=start)

    def test_retry_runs_only_the_failed_and_skipped_steps_as_a_new_mission(self):
        mid = self.mission()
        self.assertIn(self.rt.wait(mid, 20), ("failed", "partial"))
        before = [(s["idx"], s["status"]) for s in self.rt._steps(mid)]
        self.assertEqual(before, [(1, "failed"), (2, "skipped")])
        new, msg = self.rt.retry(mid)
        self.assertIsNotNone(new, msg)
        self.assertEqual(self.rt.wait(new, 20), "completed")
        self.assertEqual(self.calls, ["weather", "weather", "windows"])
        self.assertEqual([(s["idx"], s["status"]) for s in self.rt._steps(mid)], before)   # the old record never changed
        self.assertEqual(self.rt._m(new)["origin"], f"retry:{mid}")
        self.assertIn("retried_as", [j["event"] for j in self.rt.journal(mid)])

    def test_agents_page_retry_action_creates_a_new_mission(self):
        mid = self.mission()
        self.assertIn(self.rt.wait(mid, 20), ("failed", "partial"))
        from pacman_ai.winapp.gui import GuiApi
        api = object.__new__(GuiApi)
        api.app = self.app
        result = api.opmissions_action({"action": "retry", "id": mid})
        self.assertTrue(result["ok"], result["message"])
        self.assertIsNotNone(result["mission_id"])
        self.assertEqual(self.rt._m(result["mission_id"])["origin"], f"retry:{mid}")
        self.assertEqual(self.rt.wait(result["mission_id"], 20), "completed")

    def test_agents_page_reassign_action_uses_runtime_tool_scope(self):
        mid = self.mission(start=False)
        from pacman_ai.winapp.gui import GuiApi
        api = object.__new__(GuiApi)
        api.app = self.app

        denied = api.opmissions_action({"action": "reassign", "id": mid, "step": 2, "agent": "research_agent"})
        self.assertFalse(denied["ok"])
        self.assertIn("can't use app.windows", denied["message"])
        self.assertEqual(json.loads(self.rt._steps(mid)[1]["spec"])["specialist"], "windows_operator")

        moved = api.opmissions_action({"action": "reassign", "id": mid, "step": 2, "agent": "intelligence_analyst"})
        self.assertTrue(moved["ok"], moved["message"])
        self.assertIn("now belongs to the Intelligence Analyst", moved["message"])
        self.assertEqual(json.loads(self.rt._steps(mid)[1]["spec"])["specialist"], "intelligence_analyst")

    def test_delegate_auto_reassigns_only_after_a_pure_tool_scope_refusal(self):
        from types import SimpleNamespace

        class ScopeRejectingOrchestrator:
            def __init__(self):
                self.roles = []

            def run(self, prompt, **kwargs):
                scope = kwargs["scope"]
                self.roles.append(scope.specialist.id)
                if scope.specialist.id == "intelligence_analyst":
                    reason = scope.admit("browser.search", {})
                    return SimpleNamespace(ok=False, answer=f"REFUSED: {reason}", steps=[])
                return SimpleNamespace(ok=True, answer="Found and checked two independent sources", steps=[])

        scripted = ScopeRejectingOrchestrator()
        self.rt.orch = scripted
        mid = self.rt.create(
            "Research the current requirements",
            [{"kind": "delegate", "task": "Find and compare the official requirements", "specialist": "intelligence_analyst"}],
            specialist="intelligence_analyst", interactive=False, start=True,
        )

        self.assertEqual(self.rt.wait(mid, 20), "completed")
        self.assertEqual(scripted.roles[0], "intelligence_analyst")
        self.assertGreaterEqual(len(scripted.roles), 2)
        final_role = scripted.roles[-1]
        from pacman_ai.core import specialists as SP
        self.assertNotEqual(final_role, "intelligence_analyst")
        self.assertTrue(SP.get(final_role).allows("browser.search"))
        self.assertEqual(json.loads(self.rt._steps(mid)[0]["spec"])["specialist"], final_role)
        recovery = [j for j in self.rt.journal(mid) if j["event"] == "step_auto_reassigned"]
        self.assertEqual(len(recovery), 1)
        self.assertEqual(json.loads(recovery[0]["data"])["frm"], "intelligence_analyst")
        self.assertEqual(json.loads(recovery[0]["data"])["to"], final_role)

    def test_delegate_does_not_auto_reassign_after_any_action_was_admitted(self):
        from types import SimpleNamespace

        class PartlyExecutedOrchestrator:
            def __init__(self):
                self.roles = []

            def run(self, prompt, **kwargs):
                scope = kwargs["scope"]
                self.roles.append(scope.specialist.id)
                if scope.specialist.id == "intelligence_analyst":
                    self.assertion = scope.admit("system.info", {})
                    scope.admit("browser.search", {})
                    return SimpleNamespace(ok=False, answer="The research step failed", steps=[])
                return SimpleNamespace(ok=True, answer="unexpected fallback", steps=[])

        scripted = PartlyExecutedOrchestrator()
        self.rt.orch = scripted
        mid = self.rt.create(
            "Diagnose then research",
            [{"kind": "delegate", "task": "Inspect system state and research a related issue", "specialist": "intelligence_analyst"}],
            specialist="intelligence_analyst", interactive=False, start=True,
        )

        self.assertIn(self.rt.wait(mid, 20), ("failed", "partial"))
        self.assertEqual(scripted.roles, ["intelligence_analyst"])
        self.assertNotIn("step_auto_reassigned", [j["event"] for j in self.rt.journal(mid)])

    def test_delegate_recovery_respects_mission_wide_tool_allow_list(self):
        from types import SimpleNamespace

        class RestrictedOrchestrator:
            def __init__(self):
                self.roles = []

            def run(self, prompt, **kwargs):
                scope = kwargs["scope"]
                self.roles.append(scope.specialist.id)
                reason = scope.admit("browser.search", {})
                return SimpleNamespace(ok=False, answer=f"REFUSED: {reason}", steps=[])

        scripted = RestrictedOrchestrator()
        self.rt.orch = scripted
        mid = self.rt.create(
            "Research within the mission's tool restrictions",
            [{"kind": "delegate", "task": "Search for official requirements", "specialist": "intelligence_analyst"}],
            specialist="intelligence_analyst", tools=["system.info"], interactive=False, start=True,
        )

        self.assertIn(self.rt.wait(mid, 20), ("failed", "partial"))
        self.assertEqual(scripted.roles, ["intelligence_analyst"])
        self.assertNotIn("step_auto_reassigned", [j["event"] for j in self.rt.journal(mid)])

    def test_recovery_guidance_distinguishes_safe_retry_from_unknown_outcomes(self):
        guidance = self.rt._recovery_guidance
        self.assertTrue(guidance("failed", "transient", True)["safe_to_retry"])
        self.assertFalse(guidance("failed", "transient", False)["safe_to_retry"])
        self.assertFalse(guidance("failed", "verification", True)["safe_to_retry"])
        self.assertFalse(guidance("uncertain", "cancelled", False)["safe_to_retry"])
        self.assertIn("Inspect the app or file first", guidance("uncertain", "cancelled", False)["next_step"])
        self.assertIsNone(guidance("done", "", True))

    def test_mission_view_includes_recovery_guidance_for_failed_steps(self):
        mid = self.mission(start=False)
        step = self.rt._steps(mid)[0]
        self.app.db.run(
            "UPDATE op_steps SET status='failed', error_kind='verification', error='postcondition not observed' WHERE id=?",
            (step["id"],),
        )
        view = self.rt.get(mid)
        recovery = view["steps"][0]["recovery"]
        self.assertEqual(recovery["summary"], "The action ran, but its result could not be verified.")
        self.assertFalse(recovery["safe_to_retry"])
        self.assertIn("Inspect the real app or file state", recovery["next_step"])

    def test_retry_with_another_role_is_checked_against_that_roles_tools(self):
        mid = self.mission()
        self.rt.wait(mid, 20)
        new, msg = self.rt.retry(mid, step=1, role="windows_operator")       # the Operator has no weather tool
        self.assertIsNone(new)
        self.assertIn("outside the Windows Operator's tools", msg)
        new, msg = self.rt.retry(mid, step=1, role="research_agent")
        self.assertIsNotNone(new, msg)
        self.assertEqual([json.loads(s["spec"])["specialist"] for s in self.rt._steps(new)], ["research_agent", "windows_operator"])

    def test_unknown_outcomes_and_unfinished_missions_are_not_retried(self):
        mid = self.mission(start=False)
        _n, msg = self.rt.retry(mid)
        self.assertIn("only a failed or partly finished mission", msg)
        self.rt.start(mid)
        self.rt.wait(mid, 20)
        step1 = self.rt._steps(mid)[0]
        self.app.db.run("UPDATE op_steps SET status='uncertain' WHERE id=?", (step1["id"],))   # as if interrupted mid-flight
        _n, msg = self.rt.retry(mid)
        self.assertIn("may or may not have happened", msg)

    def test_reassign_only_before_a_step_starts_and_only_to_a_role_with_the_tool(self):
        mid = self.mission(start=False)
        self.assertIn("can't use app.windows", self.rt.reassign(mid, 2, "research_agent"))
        self.assertIn("now belongs to the Intelligence Analyst", self.rt.reassign(mid, 2, "intelligence_analyst"))
        self.assertEqual(json.loads(self.rt._steps(mid)[1]["spec"])["specialist"], "intelligence_analyst")
        self.assertIn("reassigned", [j["event"] for j in self.rt.journal(mid)])
        self.fail_first["weather.get"] = 0
        self.rt.start(mid)
        self.assertEqual(self.rt.wait(mid, 20), "completed")
        self.assertIn("retry mission", self.rt.reassign(mid, 1, "research_agent"))   # finished: points to retry instead
        other = self.mission(start=False)
        self.app.db.run("UPDATE op_steps SET status='done' WHERE mission_id=? AND idx=1", (other,))
        self.assertIn("only a step that hasn't started", self.rt.reassign(other, 1, "research_agent"))

    def test_tools_route(self):
        from pacman_ai.core.offline import intent
        self.assertEqual(intent("retry mission 4 with the research agent"), {"tool": "op.retry", "args": {"id": "4", "agent": "research_agent"}})
        self.assertEqual(intent("give step 2 of mission 4 to the analyst")["args"], {"id": "4", "step": "2", "agent": "intelligence_analyst"})

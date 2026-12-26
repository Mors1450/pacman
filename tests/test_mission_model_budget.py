"""One model budget per mission, shared by every role (blueprint 172). Real app, real router, real usage ledger; the
specialists' model is the labelled scripted stand-in from test_agent_handoffs (MOCK)."""
from base import PMCase
from test_agent_handoffs import RoleModel, _Base

from pacman_ai.core import usage as U


class Ledger(PMCase):
    def test_totals_and_check_per_mission(self):
        app = self.make_app()
        us = app.router.usage
        with U.attributed("research_agent|41"):
            us.record("ollama", "qwen", "local", 400, "x" * 400)
        with U.attributed("software_engineer|41"):
            us.record("ollama", "qwen", "local", 400, "y" * 400)
        with U.attributed("research_agent|42"):
            us.record("ollama", "qwen", "local", 4000, "z")
        self.assertEqual(us.mission_totals(41)["calls"], 2)                       # both roles, one ledger
        self.assertEqual(us.mission_totals(42)["calls"], 1)
        self.assertEqual(U.mission_of("research_agent|41"), 41)
        self.assertIsNone(U.mission_of("mission_director|planning"))
        self.assertEqual(us.mission_check("x|41"), "")                            # no limits registered: never refused
        U.set_mission_limits(41, calls=2)
        self.addCleanup(U.clear_mission_limits, 41)
        self.assertIn("2 of 2 AI calls", us.mission_check("x|41"))
        self.assertEqual(us.mission_check("x|42"), "")                            # another mission isn't affected
        U.set_mission_limits(42, tokens=500)
        self.addCleanup(U.clear_mission_limits, 42)
        self.assertIn("of 500 tokens", us.mission_check("x|42"))

    def test_router_refuses_the_next_call_of_a_spent_mission(self):
        app = self.make_app()
        m = RoleModel({})
        app.router.backends = {"ollama": m, "offline": app.router.backends["offline"]}
        U.set_mission_limits(77, calls=1)
        self.addCleanup(U.clear_mission_limits, 77)
        with U.attributed("research_agent|77"):
            app.router.complete([{"role": "user", "content": "hi"}], "SPECIALIST: RESEARCH AGENT")
            with self.assertRaises(U.MissionBudgetExceeded):
                app.router.complete([{"role": "user", "content": "again"}], "SPECIALIST: RESEARCH AGENT")
        self.assertEqual(len(m.calls), 1)                                         # the refused call never reached the model
        app.router.complete([{"role": "user", "content": "outside a mission"}], "plain chat")   # chat is never limited by it


class MissionBlocks(_Base):
    def test_mission_blocks_when_its_shared_budget_is_used(self):
        self.model({"research_agent": [{"final": "a"}, {"final": "c"}], "intelligence_analyst": [{"final": "b"}, {"final": "d"}]})
        rt = self.app.opmissions
        mid = rt.create("Four steps, two AI calls allowed", [
            {"kind": "delegate", "task": "step one", "specialist": "research_agent"},
            {"kind": "delegate", "task": "step two", "specialist": "intelligence_analyst", "depends_on": [1]},
            {"kind": "delegate", "task": "step three", "specialist": "research_agent", "depends_on": [2]},
            {"kind": "delegate", "task": "step four", "specialist": "intelligence_analyst", "depends_on": [3]}],
            specialist="research_agent", budget={"max_model_calls": 2}, interactive=False, start=True)
        state = rt.wait(mid, 30)
        self.assertEqual(state, "blocked", rt.status_text(mid))
        view = rt.get(mid)
        self.assertIn("2 of 2 AI calls", view["note"])
        self.assertEqual([s["status"] for s in view["steps"]][:2], ["done", "done"])
        self.assertEqual(view["model_used"]["calls"], 2)                          # across two different roles
        self.assertEqual(view["budget"]["max_model_calls"], 2)
        self.assertTrue(any(j["event"] == "model_budget" for j in rt.journal(mid)))
        self.assertEqual(U.mission_limits(mid), {})                               # cleared when the mission stops running

    def test_defaults_and_caps(self):
        rt = self.app.opmissions
        self.assertEqual(rt._model_budget({}), {"max_model_calls": 80, "max_tokens": 400000, "max_cost_usd": 0.5})
        self.assertEqual(rt._model_budget({"max_model_calls": 10**9, "max_cost_usd": -3, "max_tokens": "lots"}),
                         {"max_model_calls": 500, "max_tokens": 400000, "max_cost_usd": 0.5})   # invalid -> default, never 'no limit'
        self.assertEqual(rt._model_budget({"max_cost_usd": 0})["max_cost_usd"], 0.0)                        # 0 = no limit, on purpose

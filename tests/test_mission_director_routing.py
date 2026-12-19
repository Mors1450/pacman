import json
from types import SimpleNamespace

from base import PMCase
from pacman_ai.core.usage import current_tag


class MissionDirectorRouting(PMCase):
    def test_op_start_planning_uses_mission_director_agent_route(self):
        app = self.make_app()
        seen = []
        prompts = []

        class PlannerProbe:
            def complete(self, messages, system, **kwargs):
                seen.append(current_tag())
                prompts.append(messages[-1]["content"])
                return SimpleNamespace(
                    backend="ollama",
                    text=json.dumps({"steps": [{
                        "kind": "delegate",
                        "task": "research official documentation",
                        "specialist": "research_agent",
                        "depends_on": [],
                    }]}),
                )

        app.opmissions.router = PlannerProbe()
        steps = app.opmissions.propose("research and summarize the official documentation", "windows_operator")

        self.assertEqual(seen, ["mission_director|planning"])
        self.assertIn("research_agent", prompts[0])
        self.assertIn("software_engineer", prompts[0])
        self.assertIn('"kind":"delegate"', prompts[0])
        self.assertIn("independent read-only tasks may be parallel", prompts[0])
        self.assertEqual(current_tag(), "")  # attribution is restored after the planner call
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["kind"], "delegate")
        self.assertEqual(steps[0]["specialist"], "research_agent")

    def test_mission_director_route_is_read_from_agent_routes(self):
        app = self.make_app()
        app.cfg.set("brain.agent_routes", {"mission_director": "ollama:qwen3:8b"})
        from pacman_ai.core.usage import attributed
        with attributed("mission_director|planning"):
            self.assertEqual(app.router.agent_route(), "ollama:qwen3:8b")

import json
import threading
import time
import unittest
from unittest import mock

from base import AlwaysYes, PMCase, Scripted
from pacman_ai.core import offline
from pacman_ai.core.missions import parse_plan, split_parts


class Parsing(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_parts("1. check disk\n2) list downloads\n- read notes"), ["check disk", "list downloads", "read notes"])
        self.assertEqual(split_parts("a; b ;c"), ["a", "b", "c"])
        self.assertEqual(split_parts("just one thing"), [])
        self.assertEqual(len(split_parts(";".join("p%d" % i for i in range(12)))), 5)       # capped

    def test_parse_plan(self):
        self.assertEqual(parse_plan('{"parts": ["x", "y"]}'), ["x", "y"])
        self.assertEqual(parse_plan('sure! ["x","y"]'), ["x", "y"])
        self.assertEqual(parse_plan("nonsense"), [])
        self.assertEqual(parse_plan('{"parts": "no"}'), [])
        self.assertEqual(parse_plan('{"parts": [{"a":1}, "ok"]}'), ["ok"])


class Running(PMCase):
    def wait(self, app, mid, secs=15):
        end = time.time() + secs
        while time.time() < end:
            if app.missions.get(mid)["status"] != "running":
                return
            time.sleep(0.05)
        self.fail("mission did not finish")

    def test_parts_run_in_parallel_and_merge(self):
        app = self.make_app()
        barrier = threading.Barrier(3, timeout=5)           # all three parts must be inside the model at the same moment

        class Par(Scripted):
            def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False, tools=None):
                if "part" in messages[-1]["content"] and "result" not in messages[-1]["content"]:
                    barrier.wait()
                return json.dumps({"final": "done: " + messages[-1]["content"][:30]})
        app.router.backends = {"ollama": Par([]), "offline": app.router.backends["offline"]}
        r = app.missions.start("compare things", ["part one", "part two", "part three"])
        self.wait(app, r["id"])
        m = app.missions.get(r["id"])
        self.assertEqual(m["status"], "done")
        self.assertIn("[3]", m["result"])
        self.assertEqual(app.db.one("SELECT status FROM missions WHERE id=?", (r["id"],))["status"], "done")

    def test_partial_failure_is_reported(self):
        app = self.make_app()
        orig = app.background.orch.run

        def run(prompt, **k):
            if "bad" in prompt:
                raise RuntimeError("boom")
            return orig(prompt, **k)
        app.background.orch.run = run
        self.script(app, [{"final": "fine"}] * 5)
        r = app.missions.start("g", ["good one", "bad one"])
        self.wait(app, r["id"])
        m = app.missions.get(r["id"])
        self.assertEqual(m["status"], "partial")
        self.assertIn("FAILED", m["result"])

    def test_interrupted_mission_keeps_completed_checkpoints_and_can_resume(self):
        app = self.make_app()
        self.script(app, [{"final": "resumed successfully"}] * 2)
        parts = [
            {"prompt": "already finished", "bid": None, "status": "done", "result": "kept result",
             "attempts": 1, "checkpoint": "completed"},
            {"prompt": "finish remaining work", "bid": 9999, "status": "running", "result": "",
             "attempts": 1, "checkpoint": "launched", "retry_safe": True},
        ]
        mid = app.db.run("INSERT INTO missions(goal,status,result,parts,ts) VALUES (?,?,?,?,?)",
                         ("recover this mission", "running", "", json.dumps(parts), time.time()))
        from pacman_ai.core.missions import Missions
        app.missions = Missions(app.db, app.background, app.router, app.bus, app.notifier)
        recovered = app.missions.get(mid)
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["parts"][0]["result"], "kept result")
        self.assertEqual(recovered["parts"][1]["status"], "interrupted")
        message = app.missions.resume(mid)
        self.assertIn("restarted 1", message)
        self.wait(app, mid)
        finished = app.missions.get(mid)
        self.assertEqual(finished["status"], "done")
        self.assertIn("kept result", finished["result"])
        self.assertIn("resumed successfully", finished["result"])
        self.assertIsNotNone(app.registry.get("mission.resume"))

    def test_unsafe_interrupted_mission_requires_explicit_retry(self):
        app = self.make_app()
        self.script(app, [{"final": "rerun only after explicit request"},
                           {"final": "string retry flag was not trusted"}])
        parts = [
            {"prompt": "possibly already performed an action", "bid": None, "status": "running", "result": "",
             "attempts": 1, "checkpoint": "launched", "retry_safe": False},
            {"prompt": "untrusted string retry flag", "bid": None, "status": "running", "result": "",
             "attempts": 1, "checkpoint": "launched", "retry_safe": "true"},
        ]
        mid = app.db.run("INSERT INTO missions(goal,status,result,parts,ts) VALUES (?,?,?,?,?)",
                         ("recover cautiously", "running", "", json.dumps(parts), time.time()))
        from pacman_ai.core.missions import Missions
        app.missions = Missions(app.db, app.background, app.router, app.bus, app.notifier)

        message = app.missions.resume(mid)
        self.assertIn("retry_interrupted=true", message)
        self.assertEqual([p["status"] for p in app.missions.get(mid)["parts"]], ["interrupted", "interrupted"])
        self.assertEqual([p["attempts"] for p in app.missions.get(mid)["parts"]], [1, 1])

        message = app.missions.resume(mid, retry_interrupted=True)
        self.assertIn("explicitly retried interrupted", message)
        self.wait(app, mid)
        finished = app.missions.get(mid)
        self.assertEqual(finished["status"], "done")
        self.assertEqual([p["attempts"] for p in finished["parts"]], [2, 2])
        self.assertIn("rerun only after explicit request", finished["result"])
        self.assertIn("string retry flag was not trusted", finished["result"])

    def test_lost_same_process_worker_is_marked_interrupted_not_replayed(self):
        app = self.make_app()
        with mock.patch.object(app.background, "start", return_value=777):
            mission = app.missions.start("check recovery state", ["possibly mutating task"])
        app.background.jobs.pop(777, None)

        message = app.missions.resume(mission["id"])
        recovered = app.missions.get(mission["id"])
        self.assertIn("retry_interrupted=true", message)
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["parts"][0]["status"], "interrupted")
        self.assertEqual(recovered["parts"][0]["attempts"], 1)

    def test_explicit_interrupted_retry_requires_guardian_approval(self):
        app = self.make_app()
        parts = [{"prompt": "possibly already performed an action", "bid": None, "status": "interrupted",
                  "result": "", "attempts": 1, "checkpoint": "interrupted", "retry_safe": False}]
        mid = app.db.run("INSERT INTO missions(goal,status,result,parts,ts) VALUES (?,?,?,?,?)",
                         ("approval required", "interrupted", "", json.dumps(parts), time.time()))
        from pacman_ai.ext.registry import CallContext
        from pacman_ai.security.approvals import DenyApprover

        result = app.registry.call("mission.resume", {"id": str(mid), "retry_interrupted": "true"},
                                   CallContext(DenyApprover(), "test"))
        self.assertFalse(result.ok)
        self.assertEqual(app.missions.get(mid)["parts"][0]["status"], "interrupted")
        self.assertEqual(app.missions.get(mid)["parts"][0]["attempts"], 1)

    def test_failed_parts_retry_only_when_requested_and_keep_completed_checkpoints(self):
        app = self.make_app()
        original_run = app.background.orch.run
        self.script(app, [{"final": "good checkpoint"}, {"final": "recovered bad part"}])

        def fail_one(prompt, **kwargs):
            if "bad part" in prompt:
                raise RuntimeError("temporary failure")
            return original_run(prompt, **kwargs)

        app.background.orch.run = fail_one
        mission = app.missions.start("recover partial work", ["good part", "bad part"])
        self.wait(app, mission["id"])
        before = app.missions.get(mission["id"])
        self.assertEqual(before["status"], "partial")
        self.assertEqual([p["status"] for p in before["parts"]], ["done", "failed"])

        unchanged = app.missions.resume(mission["id"])
        self.assertIn("retry_failed=true", unchanged)
        self.assertEqual(app.missions.get(mission["id"])["parts"][0]["attempts"], 1)

        app.background.orch.run = original_run
        resumed = app.missions.resume(mission["id"], retry_failed=True)
        self.assertIn("restarted 1", resumed)
        self.wait(app, mission["id"])
        after = app.missions.get(mission["id"])
        self.assertEqual(after["status"], "done")
        self.assertEqual(after["parts"][0]["attempts"], 1)
        self.assertEqual(after["parts"][0]["result"], "good checkpoint")
        self.assertEqual(after["parts"][1]["attempts"], 2)
        self.assertEqual(after["parts"][1]["result"], "recovered bad part")

    def test_mission_parts_receive_specialist_role_ownership(self):
        app = self.make_app()
        with mock.patch.object(app.background, "start", side_effect=[901, 902]):
            mission = app.missions.start(
                "delegate specialist work",
                ["research latest Windows security guidance", "debug this Python function"],
            )
        parts = app.missions.get(mission["id"])["parts"]
        self.assertEqual(parts[0]["role_id"], "research_agent")
        self.assertEqual(parts[0]["role_name"], "Research Agent")
        self.assertEqual(parts[1]["role_id"], "software_engineer")
        self.assertEqual(parts[1]["role_name"], "Software Engineer")
        status = app.missions.status_text(mission["id"])
        self.assertIn("<Research Agent>", status)
        self.assertIn("<Software Engineer>", status)

    def test_unsplittable_runs_as_single(self):
        app = self.make_app()
        self.script(app, [{"final": "ok"}] * 3)
        r = app.missions.start("just do one thing")
        self.assertEqual(len(r["parts"]), 1)
        self.wait(app, r["id"])

    def test_no_recursive_missions(self):
        app = self.make_app()
        out = {}

        def inside():
            try:
                app.missions.start("x", ["a", "b"])
            except RuntimeError as e:
                out["e"] = str(e)
        t = threading.Thread(target=inside, name="pacman-bg_1")
        t.start(); t.join()
        self.assertIn("can't start another mission", out["e"])

    def test_tool_status_and_intents(self):
        app = self.make_app()
        self.assertIn("No missions", app.registry.call("mission.status", {}).output)
        self.assertEqual(offline.intent("in parallel: check my disk; list my downloads")["tool"], "mission.start")
        self.assertEqual(offline.intent("mission 3")["args"]["id"], "3")
        self.assertEqual(offline.intent("cancel mission 2")["tool"], "mission.cancel")


    def test_literal_status_tool_names_route_to_the_read_only_tools_instantly(self):
        from pacman_ai.core import fastpath
        cases = (
            ("autopilot.status", "autopilot.status", {}),
            ("mission.status", "mission.status", {"id": ""}),
            ("mission.status #3", "mission.status", {"id": "3"}),
            ("autopilot status", "autopilot.status", {}),
            ("what have you worked on while i was out", "autopilot.status", {}),
            ("mission status", "mission.status", {"id": ""}),
        )
        for phrase, expected_tool, expected_args in cases:
            parsed = offline.intent(phrase)
            self.assertIsNotNone(parsed, phrase)
            self.assertEqual(parsed["tool"], expected_tool, phrase)
            self.assertEqual(parsed["args"], expected_args, phrase)
            plan = fastpath.plan(phrase, offline.intent)
            self.assertIsNotNone(plan, phrase)
            self.assertEqual(plan["tool"], expected_tool, phrase)
            self.assertEqual(plan["args"], expected_args, phrase)
            if expected_tool == "autopilot.status":
                self.assertTrue(fastpath.direct_ok(plan["tool"], "No autopilot jobs.", 1))
                self.assertTrue(fastpath.direct_ok(plan["tool"], "x" * 1000, 1))

    def test_natural_python_build_and_self_improvement_requests_route_to_real_tools(self):
        from pacman_ai.core import fastpath
        build = offline.intent("build me something in python")
        self.assertEqual(build["tool"], "code.build")
        self.assertEqual(build["args"]["lang"], "python")
        self.assertIn("task manager", build["args"]["spec"].lower())
        self.assertEqual(build["args"]["path"], "")

        improve = offline.intent("make me a better version of yourself pakman")
        self.assertEqual(improve["tool"], "evolve.run")
        self.assertIsNotNone(fastpath.plan("make me a better version of yourself pakman", offline.intent))

    def test_autopilot_status_is_returned_without_a_second_model_call(self):
        app = self.make_app()
        app.cfg.set("brain.fast_path", True)
        app.cfg.set("brain.direct_answer", True)
        res = app.ask("what have you worked on while i was out", source="voice")
        self.assertEqual(res.backend, "fast")
        self.assertTrue(res.ok)
        self.assertIn("Autopilot hasn't run anything yet", res.answer)


    def test_mission_operator_does_not_finish_after_its_first_direct_answer_tool(self):
        app = self.make_app()
        app.cfg.set("brain.direct_answer", True)
        self.script(app, [
            {"tool": "mission.status", "args": {}},
            {"tool": "autopilot.status", "args": {}},
            {"final": "I checked both mission and autopilot status."},
        ])
        result = app.ask(
            "do everything for me: check mission status and autopilot status",
            approver=AlwaysYes(),
        )
        self.assertTrue(result.ok, result.answer)
        self.assertEqual([s["tool"] for s in result.steps], ["mission.status", "autopilot.status"])
        self.assertIn("checked both", result.answer.lower())

    def test_empty_goal_rejected(self):
        app = self.make_app()
        with self.assertRaises(ValueError):
            app.missions.start("  ")


if __name__ == "__main__":
    unittest.main()

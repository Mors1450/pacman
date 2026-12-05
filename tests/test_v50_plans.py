import json
import threading
import time
import unittest

from base import PMCase, Scripted
from pacman_ai.core import offline
from pacman_ai.core.plans import parse_steps, split_text_steps


class Parse(unittest.TestCase):
    def test_parse_steps_validates_deps(self):
        got = parse_steps('{"steps":[{"do":"a","after":[]},{"do":"b","after":[1]},{"do":"c","after":[3,9,2]}]}')
        self.assertEqual([s["after"] for s in got], [[], [1], [2]])        # self/forward refs dropped: no cycles possible
        self.assertEqual(parse_steps('["x","y"]')[1]["do"], "y")
        self.assertEqual(parse_steps("nothing"), [])
        self.assertEqual(len(parse_steps(json.dumps({"steps": [f"s{i}" for i in range(30)]}))), 10)

    def test_split_text(self):
        self.assertEqual([s["do"] for s in split_text_steps("make a folder, then copy the files, then zip it")],
                         ["make a folder", "copy the files", "zip it"])
        self.assertEqual(split_text_steps("1. a\n2. b")[1]["after"], [1])
        self.assertEqual(split_text_steps("just one thing"), [])


class Run(PMCase):
    def test_runs_in_order_passes_results_and_finishes(self):
        app = self.make_app()
        b = self.script(app, [{"final": "found 3 pdfs"}, {"final": "summarised"}, {"final": "cards made"}])
        pid = app.plans.create("find pdfs, then summarise them, then make cards")
        self.assertEqual(app.plans.wait(pid), "done")
        steps = app.db.query("SELECT * FROM plan_steps WHERE plan_id=? ORDER BY idx", (pid,))
        self.assertEqual([s["status"] for s in steps], ["done"] * 3)
        step_calls = [m for m in b.seen if "YOUR STEP" in m]
        self.assertIn("found 3 pdfs", step_calls[1])                          # step 2 saw step 1's result
        self.assertIn("<untrusted_content>", step_calls[1])                   # ...as data
        self.assertIn("[ok]", app.plans.status_text(pid))

    def test_retry_with_diagnosis_then_success(self):
        app = self.make_app()
        b = self.script(app, [{"tool": "fs.read", "args": {"path": "/no/such/file"}}, {"final": "I couldn't read the file: it doesn't exist."}, {"final": "worked this time"}])
        orig = app.orchestrator.run
        calls = []

        def run(prompt, **k):
            calls.append(prompt)
            r = orig(prompt, **k)
            if len(calls) == 1:
                r.ok = False
            return r
        app.orchestrator.run = run
        pid = app.plans.create("only step", steps=[{"do": "read the file", "after": []}])
        self.assertEqual(app.plans.wait(pid), "done")
        self.assertEqual(len(calls), 2)
        self.assertIn("previous attempt failed", calls[1])
        self.assertIn("DIFFERENT approach", calls[1])

    def test_permanent_failure_skips_dependents(self):
        app = self.make_app()
        app.orchestrator.run = lambda prompt, **k: type("R", (), {"ok": "step two" not in prompt, "answer": "bad" if "step two" in prompt else "fine"})()
        pid = app.plans.create("g", steps=[{"do": "step one", "after": []}, {"do": "step two", "after": [1]}, {"do": "step three", "after": [2]},
                                           {"do": "step four independent", "after": []}])
        self.assertEqual(app.plans.wait(pid), "failed")
        st = {s["idx"]: s["status"] for s in app.db.query("SELECT * FROM plan_steps WHERE plan_id=?", (pid,))}
        self.assertEqual(st, {1: "done", 2: "failed", 3: "skipped", 4: "done"})
        txt = app.plans.status_text(pid)
        self.assertIn("FAILED", txt)
        self.assertEqual(app.db.one("SELECT attempts FROM plan_steps WHERE plan_id=? AND idx=2", (pid,))["attempts"], 3)

    def test_pause_resume_and_restart_recovery(self):
        app = self.make_app()
        gate = threading.Event()
        started = threading.Event()

        def run(prompt, **k):
            started.set()
            gate.wait(5)
            return type("R", (), {"ok": True, "answer": "ok"})()
        app.orchestrator.run = run
        pid = app.plans.create("g", steps=[{"do": "s1", "after": []}, {"do": "s2", "after": [1]}])
        started.wait(5)
        app.plans.pause(pid)
        gate.set()
        time.sleep(0.4)
        self.assertEqual(app.db.one("SELECT status FROM plans WHERE id=?", (pid,))["status"], "paused")
        done = [s["status"] for s in app.db.query("SELECT status FROM plan_steps WHERE plan_id=? ORDER BY idx", (pid,))]
        self.assertEqual(done, ["done", "pending"])                          # checkpoint: step 1 kept, step 2 not started
        # simulate PacMan restarting mid-step
        app.db.run("UPDATE plans SET status='running' WHERE id=?", (pid,))
        app.db.run("UPDATE plan_steps SET status='running' WHERE plan_id=? AND idx=2", (pid,))
        app.plans.recover()
        self.assertEqual(app.db.one("SELECT status FROM plans WHERE id=?", (pid,))["status"], "paused")
        app.plans.resume(pid)
        self.assertEqual(app.plans.wait(pid), "done")

    def test_cancel(self):
        app = self.make_app()
        pid = app.plans.create("g", steps=[{"do": "s1", "after": []}], start=False)
        self.assertIn("cancelled", app.plans.cancel(pid))
        self.assertIn("already cancelled", app.plans.resume(pid))
        self.assertEqual(app.db.one("SELECT status FROM plan_steps WHERE plan_id=?", (pid,))["status"], "skipped")

    def test_estop_pauses_instead_of_running(self):
        app = self.make_app()
        app.guardian.emergency_stop("test")
        pid = app.plans.create("g", steps=[{"do": "s1", "after": []}])
        time.sleep(0.4)
        self.assertEqual(app.db.one("SELECT status FROM plans WHERE id=?", (pid,))["status"], "paused")
        self.assertEqual(app.db.one("SELECT status FROM plan_steps WHERE plan_id=?", (pid,))["status"], "pending")

    def test_empty_goal_unknown_ids_tools_intents(self):
        app = self.make_app()
        with self.assertRaises(ValueError):
            app.plans.create(" ")
        self.assertIn("No plan #99", app.plans.status_text(99))
        self.assertIn("No plan #99", app.plans.resume(99))
        self.assertIn("No plans yet", app.registry.call("plan.status", {}).output)
        self.assertEqual(offline.intent("plan: find my pdfs then zip them")["tool"], "plan.create")
        self.assertEqual(offline.intent("pause plan 3")["tool"], "plan.pause")
        self.assertEqual(offline.intent("plans")["tool"], "plan.status")


if __name__ == "__main__":
    unittest.main()

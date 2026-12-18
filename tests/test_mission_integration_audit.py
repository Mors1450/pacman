"""Integration audit (2026-12-18): the mission runtime's controls working TOGETHER with agent handoffs.

Parallel read-only steps share ONE action budget; pause during a parallel batch; restart while a step is being independently
verified (the work is never re-run, only the check); restart in the middle of a routed review; cancel during a review.
Real app (registry, Guardian, scopes, SQLite, files); each specialist's model is the labelled scripted stand-in from
test_agent_handoffs (RoleModel, MOCK). Evidence: Unit (portable)."""
import json
import threading
import time

from test_agent_handoffs import RoleModel, _Base, all_text, first_artifact, last


class BudgetAcrossParallelSteps(_Base):
    def test_parallel_agents_cannot_overspend_the_mission_budget(self):
        def burn(tag, n):                      # distinct calls (the orchestrator stops identical repeats by itself)
            return [{"tool": "artifact.read", "args": {"artifact": f"{tag}{i:015d}"}} for i in range(n)] + [{"final": "done"}]
        self.model({"research_agent": burn("a", 4), "intelligence_analyst": burn("b", 4), "memory_context": burn("c", 4)})
        rt = self.app.opmissions
        mid = rt.create("budget", [{"kind": "delegate", "task": "a", "specialist": "research_agent"},
                                   {"kind": "delegate", "task": "b", "specialist": "intelligence_analyst"},
                                   {"kind": "delegate", "task": "c", "specialist": "memory_context"}],
                        specialist="research_agent", budget={"max_actions": 5}, interactive=False, start=True)
        rt.wait(mid, 30)
        self.assertTrue(any(j["event"] == "parallel" for j in rt.journal(mid)))
        self.assertLessEqual(rt._m(mid)["actions_used"], 5)                        # 3 agents x 4 calls wanted 12
        refused = sum(json.loads(j["data"] or "{}").get("refused", 0) for j in rt.journal(mid) if j["event"] == "step_done")
        budget_msgs = [e for e in self.app.audit.tail(400) if "action budget" in json.dumps(e)]
        self.assertTrue(refused or budget_msgs, "the over-budget calls must be refused, not silently run")


class PauseDuringParallelBatch(_Base):
    def test_pause_lets_running_steps_finish_and_starts_nothing_new(self):
        release, started = threading.Event(), threading.Event()

        def slow(msgs, sys):
            started.set()
            release.wait(8)
            return {"final": "finished"}
        m = self.model({"research_agent": [slow], "intelligence_analyst": [slow], "memory_context": [{"final": "combined"}]})
        rt = self.app.opmissions
        mid = rt.create("pause", [{"kind": "delegate", "task": "a", "specialist": "research_agent"},
                                  {"kind": "delegate", "task": "b", "specialist": "intelligence_analyst"},
                                  {"kind": "delegate", "task": "c", "specialist": "memory_context", "depends_on": [1, 2]}],
                        specialist="research_agent", interactive=False, start=True)
        self.assertTrue(started.wait(5))
        rt.pause(mid)
        release.set()
        self.assertEqual(rt.wait(mid, 20, until={"paused"}), "paused")
        st = {s["idx"]: s["status"] for s in rt.get(mid)["steps"]}
        self.assertEqual(st, {1: "done", 2: "done", 3: "pending"})                 # running work finished; nothing new started
        self.assertFalse(any(r == "memory_context" for r, _ in m.calls))
        rt.start(mid)
        self.assertEqual(rt.wait(mid, 20), "completed")
        self.assertEqual(sum(1 for r, _ in m.calls if r in ("research_agent", "intelligence_analyst")), 2)   # never re-run


class RestartDuringVerificationAndReview(_Base):
    def test_restart_while_verifying_rechecks_but_never_reruns_the_work(self):
        rt = self.app.opmissions
        mid = rt.create("verify after crash", [{"kind": "delegate", "task": "write the answer", "specialist": "software_engineer",
                                                 "verify": {"kind": "agent"}}], specialist="software_engineer", interactive=False)
        ws = json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"]
        a = rt.artifacts.publish(mid, "1", "software_engineer", ws, text="42", name="answer.txt", description="answer")
        self.app.db.run("UPDATE op_missions SET status='running' WHERE id=?", (mid,))
        self.app.db.run("UPDATE op_steps SET status='verifying', attempts=1, result='wrote 42' WHERE mission_id=?", (mid,))
        app2 = self.make_app()
        m2 = RoleModel({"verification_agent": [lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": first_artifact(last(msgs))}},
                                               {"final": '{"verdict":"passed","evidence":"answer.txt holds 42"}'}]})
        app2.router.backends = {"ollama": m2, "offline": app2.router.backends["offline"]}
        app2.opmissions.start(mid)
        self.assertEqual(app2.opmissions.wait(mid, 20), "completed")
        self.assertFalse(any(r == "software_engineer" for r, _ in m2.calls))        # the (non-idempotent) work was not repeated
        self.assertEqual(app2.opmissions.artifacts.get(a["id"])["verification"], "passed")
        self.assertEqual(len(app2.opmissions.artifacts.list(mid, include_old=True)), 1)

    def test_restart_mid_review_reruns_only_the_read_only_review(self):
        rt = self.app.opmissions
        mid = rt.create("review after crash", [{"kind": "delegate", "task": "draft", "specialist": "software_engineer"}],
                        specialist="software_engineer", interactive=False)
        ws = json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"]
        a = rt.artifacts.publish(mid, "1", "software_engineer", ws, text="draft v1", name="d.md", description="d")
        r = rt.artifacts.request_review(mid, a["id"], "software_engineer", "verification_agent", "ok?")
        self.app.db.run("UPDATE op_steps SET status='done', attempts=1, result='drafted' WHERE mission_id=? AND idx=1", (mid,))
        idx = rt.route_review(mid, r, "1")
        self.app.db.run("UPDATE op_missions SET status='running' WHERE id=?", (mid,))
        self.app.db.run("UPDATE op_steps SET status='running', attempts=1 WHERE mission_id=? AND idx=?", (mid, idx))
        app2 = self.make_app()
        self.assertEqual({s["idx"]: s["status"] for s in app2.opmissions.get(mid)["steps"]}, {1: "done", idx: "pending"})
        m2 = RoleModel({"verification_agent": [
            lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": a["id"]}},
            lambda msgs, sys: {"tool": "review.respond", "args": {"review": str(r["id"]), "verdict": "approved", "notes": "fine"}},
            {"final": "approved"}]})
        app2.router.backends = {"ollama": m2, "offline": app2.router.backends["offline"]}
        app2.opmissions.start(mid)
        self.assertEqual(app2.opmissions.wait(mid, 20), "completed", app2.opmissions.status_text(mid))
        self.assertFalse(any(x == "software_engineer" for x, _ in m2.calls))
        self.assertEqual(app2.opmissions.artifacts.review(r["id"])["status"], "approved")
        self.assertEqual(app2.opmissions.artifacts.get(a["id"])["verification"], "passed")


class CancelDuringReview(_Base):
    def test_cancel_while_the_reviewer_works_records_no_verdict(self):
        entered, release = threading.Event(), threading.Event()

        def stall(msgs, sys):
            entered.set()
            release.wait(8)
            return {"tool": "review.respond", "args": {"review": "1", "verdict": "approved", "notes": "late"}}
        self.model({
            "software_engineer": [
                {"tool": "artifact.publish", "args": {"text": "x", "name": "x.txt", "description": "x"}},
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": first_artifact(all_text(msgs)[-400:]),
                                                                     "reviewer": "verification_agent", "question": "ok?"}},
                {"final": "sent"}],
            "verification_agent": [lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": first_artifact(all_text(msgs))}}, stall]})
        rt = self.app.opmissions
        mid = rt.create("cancel review", [{"kind": "delegate", "task": "make x", "specialist": "software_engineer"}],
                        specialist="software_engineer", interactive=False, start=True)
        self.assertTrue(entered.wait(10))
        rt.cancel(mid)
        release.set()
        self.assertEqual(rt.wait(mid, 20, until={"cancelled", "failed", "completed", "partial"}), "cancelled")
        time.sleep(0.2)
        self.assertEqual([x["status"] for x in rt.artifacts.reviews(mid)], ["routed"])     # the late verdict was refused
        self.assertEqual(rt.artifacts.list(mid)[0]["verification"], "unverified")


class DelegatedPersona(_Base):
    def test_a_delegated_step_keeps_its_assigned_specialist(self):
        """The task text sounds like coding, but the Director assigned the Windows Operator: the model is told it is the
        Windows Operator (no second 'ACTIVE SPECIALIST' picked from the wording)."""
        seen = []
        self.model({"windows_operator": [lambda msgs, sys: seen.append(sys) or {"final": "ok"}]})
        rt = self.app.opmissions
        mid = rt.create("persona", [{"kind": "delegate", "task": "debug the python script and fix the code", "specialist": "windows_operator"}],
                        specialist="windows_operator", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 20), "completed")
        self.assertEqual(len(seen), 1)
        self.assertIn("ACTIVE SPECIALIST: Windows Operator (windows_operator)", seen[0])
        self.assertNotIn("SPECIALIST: SOFTWARE ENGINEER", seen[0])
        self.assertNotIn("Software Engineer (software_engineer)", seen[0])

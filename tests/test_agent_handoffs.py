"""Real agent-to-agent coordination through the mission runtime (core/missionrt.py + core/artifacts.py).

Each specialist's model is a labelled scripted stand-in (RoleModel, MOCK): it decides which tool to call from what the
runtime actually showed it (artifact ids, review numbers), so the test proves the real plumbing: dependency-ordered dispatch,
bounded parallelism for independent read-only work, serialized mutating work, structured inputs (the dependencies'
artifacts), publication and hash-checked consumption, reviews routed by the Mission Director, a fix routed back to the
author after 'changes requested', independent Verification Agent checks, and cancellation / Emergency Stop mid-handoff.
Everything except the model is the real app (registry, Guardian, scopes, SQLite, filesystem). Evidence: Unit (portable)."""
import json
import re
import threading
import time

from base import PMCase

from pacman_ai.core.brain import Backend

ROLES = {"RESEARCH AGENT": "research_agent", "SOFTWARE ENGINEER": "software_engineer", "VERIFICATION AGENT": "verification_agent",
         "INTELLIGENCE ANALYST": "intelligence_analyst", "MEMORY & CONTEXT AGENT": "memory_context", "WINDOWS OPERATOR": "windows_operator"}


class RoleModel(Backend):
    """MOCK model: one script per specialist; a script item is a dict reply or a function(messages, system) -> dict."""
    kind, name = "local", "ollama"

    def __init__(self, scripts, gate=None):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.lock, self.gate, self.calls = threading.Lock(), gate, []

    def available(self):
        return True

    def complete(self, messages, system, max_tokens=1024, temperature=0.3, images=None, json_mode=False):
        role = next((r for label, r in ROLES.items() if f"SPECIALIST: {label}" in system), "other")
        with self.lock:
            self.calls.append((role, time.time()))
            queue = self.scripts.get(role) or []
            item = queue.pop(0) if queue else {"final": f"{role}: nothing more to do"}
        if self.gate and role in self.gate[1] and item is self.gate[2].get(role):
            try:
                self.gate[0].wait()                      # all gated roles must be IN their model call at the same time
            except threading.BrokenBarrierError:
                return json.dumps({"final": "SERIAL: the other agent was not running at the same time"})
        if callable(item):
            item = item(messages, system)
        return item if isinstance(item, str) else json.dumps(item)


def last(messages):
    return "\n".join(str(m.get("content", "")) for m in messages[-3:])


def all_text(messages):
    return "\n".join(str(m.get("content", "")) for m in messages)


def first_artifact(text):
    m = re.search(r"\b([0-9a-f]{16})\b", text)
    return m.group(1) if m else "missing"


class _Base(PMCase):
    def setUp(self):
        super().setUp()
        self.app = self.make_app()
        self.app.cfg.set("missions.max_parallel_steps", 3)

    def model(self, scripts, gate=None):
        m = RoleModel(scripts, gate)
        self.app.router.backends = {"ollama": m, "offline": self.app.router.backends["offline"]}
        return m

    def run_mission(self, steps, until=None, secs=40):
        rt = self.app.opmissions
        mid = rt.create("Prepare a short verified report", steps, specialist="research_agent",
                        interactive=False, start=True)
        return mid, rt.wait(mid, secs, until=until)


class Handoffs(_Base):

    # ------------------------------------------------------------------ publish -> consume -> review -> approve
    def test_research_to_engineer_with_routed_review(self):
        self.model({
            "research_agent": [
                {"tool": "artifact.publish", "args": {"text": "Fact: Windows 11 ships Notepad with tabs.", "name": "facts.md",
                                                      "description": "two checked facts"}},
                {"final": "Published the facts."}],
            "software_engineer": [
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": first_artifact(last(msgs))}},
                {"tool": "artifact.publish", "args": {"text": "Summary: Notepad has tabs.", "name": "summary.md",
                                                      "description": "summary built from facts.md"}},
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": re.findall(r"Published: ([0-9a-f]{16})", all_text(msgs))[-1],
                                                                     "reviewer": "verification_agent", "question": "Does the summary match the facts?"}},
                {"final": "Summary published and sent for review."}],
            "verification_agent": [
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": re.search(r"check artifact ([0-9a-f]{16})", all_text(msgs)).group(1)}},
                lambda msgs, sys: {"tool": "review.respond", "args": {"review": re.search(r"REVIEW #(\d+)", all_text(msgs)).group(1),
                                                                     "verdict": "approved", "notes": "matches facts.md"}},
                {"final": "Approved."}],
        })
        mid, state = self.run_mission([
            {"kind": "delegate", "task": "collect two facts", "specialist": "research_agent"},
            {"kind": "delegate", "task": "write a one-line summary from the facts", "specialist": "software_engineer", "depends_on": [1]}])
        self.assertEqual(state, "completed", self.app.opmissions.status_text(mid))
        rt, st = self.app.opmissions, self.app.opmissions.artifacts
        steps = rt.get(mid)["steps"]
        self.assertEqual(len(steps), 3)                                         # the review became step 3, owned by the verifier
        review_spec = json.loads(self.app.db.one("SELECT spec FROM op_steps WHERE mission_id=? AND idx=3", (mid,))["spec"])
        self.assertEqual((review_spec["specialist"], review_spec["depends_on"]), ("verification_agent", [2]))
        self.assertIn("<untrusted_content>Does the summary match the facts?</untrusted_content>", review_spec["task"])   # agent text is DATA
        arts = {a["name"]: a for a in st.list(mid)}
        self.assertEqual(set(arts), {"facts.md", "summary.md"})
        self.assertEqual((arts["facts.md"]["agent"], arts["facts.md"]["task_id"]), ("research_agent", "1"))
        self.assertEqual((arts["summary.md"]["agent"], arts["summary.md"]["task_id"]), ("software_engineer", "2"))
        self.assertEqual(arts["summary.md"]["verification"], "passed")
        uses = {(u["agent"], u["artifact_id"]) for u in st.uses(mid)}
        self.assertIn(("software_engineer", arts["facts.md"]["id"]), uses)       # consumed, hash-checked, recorded
        self.assertIn(("verification_agent", arts["summary.md"]["id"]), uses)
        self.assertEqual([r["status"] for r in st.reviews(mid)], ["approved"])
        eng_prompt = self.app.db.one("SELECT result FROM op_steps WHERE mission_id=? AND idx=1", (mid,))["result"]
        self.assertIn(arts["facts.md"]["id"], eng_prompt)                        # the step's result lists what it published
        # the engineer never got raw access to the researcher's private folder
        ws = json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"]
        self.assertFalse(any(e.get("kind") == "tool_out_of_scope" for e in self.app.audit.tail(300)))
        self.assertTrue(ws)

    # ------------------------------------------------------------------ parallel read-only work, then a dependent step
    def test_independent_read_only_steps_run_in_parallel_and_dependents_wait(self):
        gate_items = {"research_agent": {"final": "research done"}, "intelligence_analyst": {"final": "analysis done"}}
        barrier = threading.Barrier(2, timeout=8)
        self.model({"research_agent": [gate_items["research_agent"]], "intelligence_analyst": [gate_items["intelligence_analyst"]],
                    "memory_context": [{"final": "combined"}]},
                   gate=(barrier, {"research_agent", "intelligence_analyst"}, gate_items))
        mid, state = self.run_mission([
            {"kind": "delegate", "task": "research A", "specialist": "research_agent"},
            {"kind": "delegate", "task": "analyse B", "specialist": "intelligence_analyst"},
            {"kind": "delegate", "task": "combine A and B", "specialist": "memory_context", "depends_on": [1, 2]}])
        self.assertEqual(state, "completed", self.app.opmissions.status_text(mid))
        results = {s["idx"]: self.app.db.one("SELECT result, started, ended FROM op_steps WHERE id=?", (s["id"],))
                   for s in self.app.opmissions.get(mid)["steps"]}
        self.assertNotIn("SERIAL", results[1]["result"] + results[2]["result"])   # both were in their model call together
        self.assertGreaterEqual(results[3]["started"], max(results[1]["ended"], results[2]["ended"]))
        self.assertTrue(any(j["event"] == "parallel" for j in self.app.opmissions.journal(mid)))

    def test_mutating_steps_are_never_parallel(self):
        self.model({"software_engineer": [{"final": "code done"}], "windows_operator": [{"final": "desktop done"}]})
        mid, state = self.run_mission([
            {"kind": "delegate", "task": "edit code", "specialist": "software_engineer"},
            {"kind": "delegate", "task": "arrange windows", "specialist": "windows_operator"}])
        self.assertEqual(state, "completed")
        self.assertFalse(any(j["event"] == "parallel" for j in self.app.opmissions.journal(mid)))
        r = {s["idx"]: self.app.db.one("SELECT started, ended FROM op_steps WHERE id=?", (s["id"],)) for s in self.app.opmissions.get(mid)["steps"]}
        self.assertGreaterEqual(r[2]["started"], r[1]["ended"])

    # ------------------------------------------------------------------ changes requested -> fix routed back to the author
    def test_changes_requested_routes_one_fix_to_the_author(self):
        self.model({
            "software_engineer": [
                {"tool": "artifact.publish", "args": {"text": "total = 3", "name": "calc.txt", "description": "the total"}},
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": re.findall(r"Published: ([0-9a-f]{16})", all_text(msgs))[-1],
                                                                     "reviewer": "verification_agent", "question": "is the total right?"}},
                {"final": "sent for review"},
                # the FIX task routed back after the review
                lambda msgs, sys: {"tool": "artifact.publish", "args": {"text": "total = 4", "name": "calc.txt", "description": "fixed total",
                                                                       "supersedes": re.search(r"your artifact ([0-9a-f]{16})", all_text(msgs)).group(1)}},
                {"final": "fixed"}],
            "verification_agent": [
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": re.search(r"check artifact ([0-9a-f]{16})", all_text(msgs)).group(1)}},
                lambda msgs, sys: {"tool": "review.respond", "args": {"review": re.search(r"REVIEW #(\d+)", all_text(msgs)).group(1),
                                                                     "verdict": "changes_requested", "notes": "2 + 2 is 4, not 3"}},
                {"final": "needs a fix"}],
        })
        mid, state = self.run_mission([{"kind": "delegate", "task": "compute the total", "specialist": "software_engineer"}])
        self.assertEqual(state, "completed", self.app.opmissions.status_text(mid))
        st = self.app.opmissions.artifacts
        cur = st.list(mid)
        self.assertEqual([(a["name"], a["version"]) for a in cur], [("calc.txt", 2)])
        self.assertEqual(st.consume(cur[0]["id"], mid, "x", "verification_agent",
                                    json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"])["text"],
                         "total = 4")
        self.assertEqual(len(st.list(mid, include_old=True)), 2)
        self.assertEqual(len(self.app.opmissions.get(mid)["steps"]), 3)          # work, review, one fix (bounded)
        self.assertTrue(any(j["event"] == "fix_routed" for j in self.app.opmissions.journal(mid)))

    def test_a_review_without_a_verdict_fails_the_review_step(self):
        self.model({
            "software_engineer": [
                {"tool": "artifact.publish", "args": {"text": "x", "name": "x.txt", "description": "x"}},
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": re.findall(r"Published: ([0-9a-f]{16})", all_text(msgs))[-1],
                                                                     "reviewer": "verification_agent", "question": "ok?"}},
                {"final": "sent"}],
            "verification_agent": [{"final": "looks fine to me"}]})          # never calls review.respond
        mid, state = self.run_mission([{"kind": "delegate", "task": "make x", "specialist": "software_engineer"}])
        self.assertEqual(state, "partial")
        bad = [s for s in self.app.opmissions.get(mid)["steps"] if s["status"] == "failed"]
        self.assertIn("was not answered", bad[0]["error"])

    # ------------------------------------------------------------------ independent verification
    def test_verification_agent_can_fail_a_step(self):
        self.model({
            "research_agent": [{"tool": "artifact.publish", "args": {"text": "The capital of France is Lyon.", "name": "answer.txt",
                                                                     "description": "answer"}},
                               {"final": "Answer published."}],
            "verification_agent": [
                lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": first_artifact(last(msgs))}},
                {"final": 'Checked. {"verdict":"failed","evidence":"the file says Lyon; the capital is Paris"}'}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "answer: capital of France?", "specialist": "research_agent",
                                        "verify": {"kind": "agent"}, "expect": "the correct capital"}])
        self.assertEqual(state, "failed")
        s = self.app.opmissions.get(mid)["steps"][0]
        self.assertIn("verification failed", s["error"])
        self.assertEqual(self.app.opmissions.artifacts.list(mid)[0]["verification"], "failed")

    def test_verification_agent_pass_is_recorded_as_evidence(self):
        self.model({
            "research_agent": [{"tool": "artifact.publish", "args": {"text": "Paris", "name": "answer.txt", "description": "answer"}},
                               {"final": "Answer published."}],
            "verification_agent": [lambda msgs, sys: {"tool": "artifact.read", "args": {"artifact": first_artifact(last(msgs))}},
                                   {"final": '{"verdict":"passed","evidence":"answer.txt says Paris"}'}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "capital of France", "specialist": "research_agent",
                                        "verify": {"kind": "agent"}}])
        self.assertEqual(state, "completed")
        v = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=?", (mid,))["verification"])
        self.assertEqual(v["status"], "passed")
        self.assertIn("answer.txt says Paris", v["evidence"])
        self.assertEqual(self.app.opmissions.artifacts.list(mid)[0]["verification"], "passed")

    def test_passed_without_reading_the_artifact_is_not_passed(self):
        """The verifier claims 'passed' but never opened the published file: neither the step nor the artifact is 'passed'."""
        self.model({
            "research_agent": [{"tool": "artifact.publish", "args": {"text": "Paris", "name": "answer.txt", "description": "answer"}},
                               {"final": "Answer published."}],
            "verification_agent": [{"final": '{"verdict":"passed","evidence":"looks right"}'}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "capital of France", "specialist": "research_agent",
                                        "verify": {"kind": "agent"}}])
        v = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=?", (mid,))["verification"])
        self.assertEqual(v["status"], "unverified", v)
        self.assertIn("without reading", v["evidence"])
        self.assertEqual(self.app.opmissions.artifacts.list(mid)[0]["verification"], "unverified")

    def test_verification_agent_never_verifies_its_own_step(self):
        m = self.model({"verification_agent": [{"tool": "artifact.publish", "args": {"text": "ok", "name": "check.txt", "description": "c"}},
                                               {"final": "checked"}, {"final": '{"verdict":"passed","evidence":"self"}'}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "check x", "specialist": "verification_agent", "verify": {"kind": "agent"}}])
        v = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=?", (mid,))["verification"])
        self.assertEqual(v["status"], "unverified")
        self.assertIn("can't independently verify", v["evidence"])
        self.assertEqual(sum(1 for r, _ in m.calls if r == "verification_agent"), 2)    # no third (self-verify) model call
        self.assertEqual(self.app.opmissions.artifacts.list(mid)[0]["verification"], "unverified")

    def test_an_agent_cannot_get_its_own_artifact_approved(self):
        """A third agent names the AUTHOR as reviewer: refused, so the author can never approve its own artifact."""
        self.model({
            "research_agent": [{"tool": "artifact.publish", "args": {"text": "draft", "name": "draft.md", "description": "d"}},
                               {"final": "published"}],
            "intelligence_analyst": [
                lambda msgs, sys: {"tool": "review.request", "args": {"artifact": first_artifact(all_text(msgs)), "reviewer": "research_agent",
                                                                     "question": "approve your own draft"}},
                {"final": "tried"}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "draft", "specialist": "research_agent"},
                                       {"kind": "delegate", "task": "get it reviewed", "specialist": "intelligence_analyst", "depends_on": [1]}])
        st = self.app.opmissions.artifacts
        self.assertEqual(st.reviews(mid), [])
        self.assertEqual(len(self.app.opmissions.get(mid)["steps"]), 2)                # no review step was added
        self.assertEqual(st.list(mid)[0]["verification"], "unverified")

    def test_no_verdict_is_unverified_not_passed(self):
        self.model({"research_agent": [{"final": "done"}], "verification_agent": [{"final": "I think it is fine"}]})
        mid, state = self.run_mission([{"kind": "delegate", "task": "x", "specialist": "research_agent", "verify": {"kind": "agent"}}])
        self.assertEqual(state, "completed")
        v = json.loads(self.app.db.one("SELECT verification FROM op_steps WHERE mission_id=?", (mid,))["verification"])
        self.assertEqual(v["status"], "unverified")

    # ------------------------------------------------------------------ cancellation / Emergency Stop mid-handoff
    def test_emergency_stop_during_parallel_handoff(self):
        release = threading.Event()

        def slow(msgs, sys):
            release.wait(8)
            return {"tool": "artifact.publish", "args": {"text": "late", "name": "late.txt", "description": "late"}}
        self.model({"research_agent": [slow, {"final": "x"}], "intelligence_analyst": [slow, {"final": "y"}]})
        rt = self.app.opmissions
        mid = rt.create("parallel", [{"kind": "delegate", "task": "a", "specialist": "research_agent"},
                                     {"kind": "delegate", "task": "b", "specialist": "intelligence_analyst"}],
                        specialist="research_agent", interactive=False, start=True)
        end = time.time() + 5
        while not any(j["event"] == "parallel" for j in rt.journal(mid)) and time.time() < end:
            time.sleep(0.05)
        self.app.guardian.emergency_stop("test")
        release.set()
        self.assertEqual(rt.wait(mid, 20, until={"cancelled", "failed", "completed", "partial"}), "cancelled")
        self.assertEqual(rt.artifacts.list(mid), [])                              # nothing was published after the stop
        self.assertNotIn("done", {s["status"] for s in rt.get(mid)["steps"]})

    def test_artifact_tools_refuse_outside_a_mission(self):
        from pacman_ai.ext.registry import CallContext
        from base import AlwaysYes
        r = self.app.registry.call("artifact.list", {}, CallContext(AlwaysYes(), "user"))
        self.assertFalse(r.ok)
        self.assertIn("only a specialist agent working inside a mission", r.output)


class ControlCenterAfterRealHandoffs(_Base):
    """The Agent Control Center reads what the runtime recorded during a real handoff mission - nothing invented."""

    def _run(self):
        self.app.cfg.set("brain.agent_routes", {"software_engineer": "ollama:qwen2.5-coder"})
        Handoffs.test_research_to_engineer_with_routed_review(self)

    def test_cards_show_artifacts_consumption_reviews_models_and_evidence(self):
        self._run()
        from pacman_ai.core.agentview import control_center
        d = {c["id"]: c for c in control_center(self.app)["agents"]}
        self.assertEqual([p["name"] for p in d["research_agent"]["published"]], ["facts.md"])
        self.assertEqual(d["software_engineer"]["published"][0]["verification"], "passed")      # the routed review approved it
        self.assertEqual(d["software_engineer"]["consumed_24h"], 1)
        self.assertEqual(d["verification_agent"]["consumed_24h"], 1)
        self.assertEqual(d["software_engineer"]["model"], "ollama:qwen2.5-coder")
        self.assertTrue(d["research_agent"]["model"].startswith("automatic"))
        self.assertEqual(d["windows_operator"]["published"], [])                                 # did nothing: shows nothing
        self.assertEqual(d["windows_operator"]["state"], "idle")

    def test_board_shows_dependencies_while_waiting(self):
        gate = threading.Event()

        def hold(msgs, sys):
            gate.wait(10)
            return {"final": "researched"}
        self.model({"research_agent": [hold], "software_engineer": [{"final": "built"}]})
        rt = self.app.opmissions
        mid = rt.create("two steps", [{"kind": "delegate", "task": "research", "specialist": "research_agent"},
                                      {"kind": "delegate", "task": "build", "specialist": "software_engineer", "depends_on": [1]}],
                        specialist="research_agent", interactive=False, start=True)
        from pacman_ai.core.agentview import control_center
        end, board = time.time() + 5, []
        while time.time() < end:
            d = control_center(self.app)
            board = next((m["steps"] for m in d["active_missions"] if m["id"] == mid), [])
            if any(s["status"] == "running" for s in board):
                break
            time.sleep(0.05)
        gate.set()
        self.assertEqual([(s["step"], s["owner"], s["depends_on"]) for s in board],
                         [(1, "research_agent", []), (2, "software_engineer", [1])])
        self.assertEqual(board[1]["waiting_on"], [1])
        cards = {c["id"]: c for c in d["agents"]}
        self.assertEqual(cards["research_agent"]["state"], "working")
        self.assertEqual(rt.wait(mid, 20), "completed")

    def test_page_shows_real_handoffs(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception:  # noqa: BLE001
            self.skipTest("playwright is not installed")
        self._run()
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        self.app.voice = None
        hud = HudServer(self.app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        GuiApi(self.app, hud, on_quit=lambda: None)
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                self.skipTest("Chromium is not available: %s" % str(e)[:80])
            ctx = b.new_context(viewport={"width": 1273, "height": 900})
            ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
            p = ctx.new_page()
            errs = []
            p.on("pageerror", lambda e: errs.append(str(e)))
            p.goto(f"http://127.0.0.1:{hud.port}/app")
            p.wait_for_selector("#jv-ask")
            p.click("#jv-menu")
            p.click(".navset:has([data-tab=team]) .navhead"); p.click("[data-tab=team]")   # the rail: open the group, then the page
            p.wait_for_selector("#tc-cards .tc-card")
            text = p.inner_text("#tc-cards")
            self.assertIn("facts.md v1", text)
            self.assertIn("summary.md v1", text)
            self.assertIn("passed", text)
            self.assertIn("AI: ollama:qwen2.5-coder", text)
            self.assertIn("hash-checked", text)
            self.assertIn("Review #1 for software engineer: approved", text)          # recorded verdict history
            self.assertIn("No mission is running", p.inner_text("#tc-board"))
            self.assertIn("artifact published", p.inner_text("#tc-feed"))
            self.assertEqual(errs, [])
            b.close()


class RestartDuringHandoff(_Base):
    def test_crash_after_publish_never_duplicates_and_non_idempotent_work_is_not_repeated(self):
        rt = self.app.opmissions
        mid = rt.create("crash test", [{"kind": "delegate", "task": "collect facts", "specialist": "research_agent"},
                                       {"kind": "delegate", "task": "change code", "specialist": "software_engineer"}],
                        specialist="research_agent", interactive=False)
        ws = json.loads(self.app.db.one("SELECT scope FROM op_missions WHERE id=?", (mid,))["scope"])["workspace"]
        # the state a crash leaves: both steps were mid-flight; the researcher had already published its deliverable
        rt.artifacts.publish(mid, "1", "research_agent", ws, text="fact A", name="facts.md", description="facts")
        self.app.db.run("UPDATE op_missions SET status='running' WHERE id=?", (mid,))
        self.app.db.run("UPDATE op_steps SET status='running', attempts=1 WHERE mission_id=?", (mid,))
        app2 = self.make_app()                                        # restart on the same database
        steps = {s["idx"]: s for s in app2.opmissions.get(mid)["steps"]}
        self.assertEqual(steps[1]["status"], "pending")                # read-only research: retry-safe, runs again
        self.assertEqual(steps[2]["status"], "uncertain")              # code change may have happened: never repeated by itself
        self.assertEqual(app2.opmissions._m(mid)["status"], "blocked")
        app2.router.backends = {"ollama": RoleModel({"research_agent": [
            {"tool": "artifact.publish", "args": {"text": "fact A", "name": "facts.md", "description": "facts"}},
            {"final": "facts again"}]}), "offline": app2.router.backends["offline"]}
        self.assertIn("needs your check", app2.opmissions.start(mid))
        app2.opmissions.resolve(mid, 2, "skip")                          # you decide about the uncertain step
        app2.opmissions.start(mid)
        self.assertIn(app2.opmissions.wait(mid, 20), ("completed", "partial"))
        self.assertEqual(len(app2.opmissions.artifacts.list(mid, include_old=True)), 1)   # re-published identical bytes: one artifact
        self.assertEqual(app2.opmissions.get(mid)["steps"][0]["status"], "done")


class SpecialistModelBudgets(_Base):
    def test_each_delegate_uses_its_own_role_model_turn_ceiling(self):
        self.model({
            "software_engineer": [{"final": "code inspection completed"}],
            "research_agent": [{"final": "documentation research completed"}],
        })
        observed = []
        real_run = self.app.orchestrator.run

        def capture_budget(*args, **kwargs):
            observed.append(kwargs.get("max_steps"))
            return real_run(*args, **kwargs)

        self.app.orchestrator.run = capture_budget
        rt = self.app.opmissions
        mid = rt.create(
            "Run two specialists with role-specific model budgets",
            [
                {"kind": "delegate", "task": "inspect the code", "specialist": "software_engineer"},
                {"kind": "delegate", "task": "research the documentation", "specialist": "research_agent", "depends_on": [1]},
            ],
            specialist="research_agent",
            budget={"max_steps": 30, "max_actions": 50, "max_runtime_s": 3600},
            interactive=False,
            start=True,
        )

        self.assertEqual(rt.wait(mid, 20), "completed", rt.status_text(mid))
        self.assertEqual(observed, [16, 12])
        self.assertEqual(observed, [16, 12])

        # The mission ceiling still wins when it is lower than the specialist's own allowance.
        smaller = rt.create(
            "Keep the mission ceiling below the engineer role ceiling",
            [{"kind": "delegate", "task": "inspect a small code change", "specialist": "software_engineer"}],
            specialist="research_agent",
            budget={"max_steps": 8, "max_actions": 20, "max_runtime_s": 600},
            interactive=False,
            start=True,
        )
        self.assertEqual(rt.wait(smaller, 20), "completed", rt.status_text(smaller))
        self.assertEqual(observed, [16, 12, 8])

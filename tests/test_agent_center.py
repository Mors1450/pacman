"""Agent Control Center (blueprint 255/256/516): each of the seven roles' cards reflects the recorded mission state exactly -
working / waiting for your OK / queued / idle - with 24 h counts. Records are written the way core/missionrt.py writes them.
Unit on the real app + a real-browser render (skipped without Playwright)."""
import json
import time
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


def seed(app):
    from pacman_ai.core.actions import ActionSpec, VerifySpec
    now = time.time()
    db = app.db
    mid = db.run("INSERT INTO op_missions(objective,specialist,status,created,updated) VALUES(?,?,?,?,?)",
                 ("Fix the login bug and check it", "software_engineer", "running", now - 300, now))
    spec = lambda **k: json.dumps(ActionSpec(**k).to_dict())          # noqa: E731
    db.run("INSERT INTO op_steps(mission_id,idx,spec,status,started,ended,verification) VALUES(?,?,?,?,?,?,?)",
           (mid, 1, spec(kind="delegate", task="find what docs say about the login flow", specialist="researcher"), "done", now - 280, now - 200,
            json.dumps({"status": "passed", "evidence": "x"})))
    db.run("INSERT INTO op_steps(mission_id,idx,spec,status,started) VALUES(?,?,?,?,?)",
           (mid, 2, spec(tool="fs.write", args={"path": "a.py", "content": "x"}), "running", now - 30))
    db.run("INSERT INTO op_steps(mission_id,idx,spec,status) VALUES(?,?,?,?)",
           (mid, 3, spec(kind="delegate", task="click Save in the editor", specialist="windows_operator"), "awaiting_approval"))
    db.run("INSERT INTO op_steps(mission_id,idx,spec,status) VALUES(?,?,?,?)",
           (mid, 4, spec(kind="delegate", task="confirm the tests pass", specialist="verification_agent"), "pending"))
    db.run("INSERT INTO op_journal(mission_id,step_id,ts,event,data) VALUES(?,?,?,?,?)", (mid, 2, now - 30, "step_started", "{}"))
    return mid


class AgentCenter(PMCase):
    def test_cards_match_the_records(self):
        from pacman_ai.core.agentview import control_center
        app = self.make_app()
        empty = control_center(app)
        self.assertEqual(len(empty["agents"]), 7)
        self.assertEqual({a["id"]: a["model_steps_per_task"] for a in empty["agents"]}["research_agent"], 12)
        self.assertIsNone({a["id"]: a["model_steps_per_task"] for a in empty["agents"]}["mission_director"])
        self.assertEqual({a["id"]: a["model_steps_per_task"] for a in empty["agents"]}["software_engineer"], 16)
        self.assertTrue(all(a["state"] == "idle" for a in empty["agents"]))           # nothing recorded -> nothing pretended
        mid = seed(app)
        d = {a["id"]: a for a in control_center(app)["agents"]}
        self.assertEqual(d["mission_director"]["state"], "working")
        self.assertEqual(d["mission_director"]["now"]["mission"], mid)
        self.assertEqual(d["software_engineer"]["state"], "working")
        self.assertEqual(d["software_engineer"]["now"]["text"], "fs.write a.py")             # target only, never the file content
        self.assertEqual(d["windows_operator"]["state"], "waiting for your OK")
        self.assertEqual(d["verification_agent"]["state"], "queued")
        self.assertEqual((d["research_agent"]["done_24h"], d["research_agent"]["verified_24h"]), (1, 1))
        self.assertEqual(d["research_agent"]["state"], "idle")
        self.assertEqual(d["intelligence_analyst"]["state"], "idle")
        self.assertIn("no AI calls recorded", d["software_engineer"]["cost"])          # nothing recorded -> nothing claimed
        from pacman_ai.core.usage import attributed
        with attributed(f"research_agent|{mid}"):
            app.router.usage.record("openai", "gpt-x", "cloud", 4000, "an answer", {"prompt_tokens": 1000, "completion_tokens": 200})
        app.router.usage.record("ollama", "llama", "local", 400, "untagged chat")                 # not a mission step: no agent
        d = {a["id"]: a for a in control_center(app)["agents"]}
        self.assertEqual((d["research_agent"]["ai_calls"], d["research_agent"]["tokens"]), (1, 1200))
        self.assertIn("1,200 tokens", d["research_agent"]["cost"])
        self.assertEqual(d["intelligence_analyst"]["ai_calls"], 0)
        app.db.run("UPDATE op_missions SET status='cancelled' WHERE id=?", (mid,))
        d2 = {a["id"]: a for a in control_center(app)["agents"]}
        self.assertEqual(d2["software_engineer"]["state"], "idle")                     # a cancelled mission's step isn't "working"

    def test_a_real_mission_step_tags_its_ai_calls_with_its_agent(self):
        from pacman_ai.core.agentview import control_center
        from pacman_ai.ext.registry import Tool
        from test_v90_operator_missions import add_test_tools
        app = self.make_app()
        add_test_tools(app)                                                       # MOCK tools + the test specialist (role windows_operator)
        app.opmissions.backoff_base = 0.01

        def thinks():                                                             # a tool that consults the AI (recorded like the router does)
            app.router.usage.record("ollama", "llama", "local", 800, "thought about it")
            return "ok"
        app.registry.register(Tool("t.thinks", "mock: uses the AI", {}, thinks, 1, "test"))
        mid = app.opmissions.create("think once", [{"tool": "t.thinks", "args": {}}], specialist="tester", interactive=False, start=True)
        app.opmissions.wait(mid, 10)
        row = app.db.one("SELECT agent FROM ai_usage ORDER BY id DESC LIMIT 1")
        self.assertEqual(row["agent"], f"windows_operator|{mid}")
        card = {a["id"]: a for a in control_center(app)["agents"]}["windows_operator"]
        self.assertEqual(card["ai_calls"], 1)
        self.assertIn("free (local model)", card["cost"])

    def test_mission_report_keeps_verified_and_unchecked_apart(self):
        from pacman_ai.core.missionrt import report_tally
        rows = [{"status": "done", "verification": json.dumps({"status": "passed"})}, {"status": "done", "verification": ""},
                {"status": "failed", "verification": ""}, {"status": "uncertain", "verification": ""},
                {"status": "awaiting_approval", "verification": ""}, {"status": "skipped", "verification": ""}]
        t = report_tally(rows)
        for part in ("1 done and independently verified", "1 done (not independently checked)", "1 failed", "1 waiting for your OK",
                     "1 may have half-happened", "1 not run"):
            self.assertIn(part, t)

    @unittest.skipUnless(HAVE, "playwright is not installed")
    def test_page_renders_the_cards(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        seed(app)
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        GuiApi(app, hud, on_quit=lambda: None)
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
            self.assertEqual(p.locator("#tc-cards .tc-card").count(), 7)
            text = p.inner_text("#tc-cards").lower()
            self.assertIn("waiting for your ok", text)
            self.assertIn("pause mission #", text)
            self.assertIn("step started", p.inner_text("#tc-feed"))
            p.locator("#tab-team").screenshot(path=__import__("tempfile").gettempdir() + "/agent-center.png")
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()


class ActionCounts(PMCase):
    """Blueprint 256: per-agent action counts come from what the runtime recorded ('step_actions'), owned by the role that ran
    the step - including Mission Director tool steps given to another role. Tools are recording FAKES; the runtime is real."""
    def test_each_role_is_credited_with_its_own_actions(self):
        from pacman_ai.core.agentview import control_center
        from pacman_ai.ext.registry import Tool
        app = self.make_app()
        app.registry.register(Tool("weather.get", "FAKE weather", {"when?": "w"}, lambda when="": "sunny", 0, "test"))
        app.registry.register(Tool("app.windows", "FAKE windows", {}, lambda: "Notepad", 0, "test"))
        rt = app.opmissions
        mid, steps, how = rt.direct("download cs2 and open discord", intent=lambda p: (     # FAKE parser: part 1 weather, part 2 windows
            {"tool": "weather.get", "args": {}} if "cs2" in p else {"tool": "app.windows", "args": {}}),
            interactive=False, start=True, use_model=False)
        self.assertEqual(rt.wait(mid, 20), "completed")
        cards = {c["id"]: c for c in control_center(app)["agents"]}
        self.assertEqual(cards["research_agent"]["actions_24h"], 1)
        self.assertEqual(cards["windows_operator"]["actions_24h"], 1)
        self.assertEqual(cards["research_agent"]["done_24h"], 1)          # the step is the Research Agent's, not the lead's
        self.assertEqual(cards["software_engineer"]["actions_24h"], 0)
        rows = app.db.query("SELECT data FROM op_journal WHERE mission_id=? AND event='step_actions'", (mid,))
        self.assertEqual(sorted(json.loads(r["data"])["role"] for r in rows), ["research_agent", "windows_operator"])

"""Blueprint 535: a mission step parked for approval shows up in the same floating approvals box as tool approvals, and
Approve/Deny there decides exactly that one step. Also: 'approve step 2' never approves the step whose database id is 2."""
import types
import unittest

from base import PMCase
from test_v90_operator_missions import add_test_tools

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


def _gui(app):
    from pacman_ai.winapp.gui import GuiApi
    return GuiApi(app, types.SimpleNamespace(state=lambda: {"approvals": [], "brain": "", "estop": False, "tasks": [],
                                                                   "system": {}, "memories": 0}), on_quit=lambda: None)


class StepNumbers(PMCase):
    def test_step_number_never_matches_a_different_steps_database_id(self):
        app = self.make_app()
        add_test_tools(app)
        rt = app.opmissions
        first = rt.create("one step", [{"tool": "t.risky", "args": {"to": "a"}}], specialist="tester", interactive=False)
        rt.cancel(first)
        mid = rt.create("three steps", [{"tool": "t.risky", "args": {"to": f"x{i}"}, "depends_on": [i - 1] if i > 1 else []}
                                        for i in (1, 2, 3)], specialist="tester", interactive=False, start=True)
        self.assertEqual(rt.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        steps = {s["idx"]: s for s in rt.get(mid)["steps"]}
        self.assertEqual(steps[1]["status"], "awaiting_approval")
        self.assertEqual(steps[1]["id"], 2)                          # the database id of step 1 is 2 here
        self.assertNotEqual(steps[2]["status"], "awaiting_approval")
        msg = rt.approve(mid, 2)                                      # step 2 isn't waiting: nothing is approved
        self.assertIn("no step waiting", msg)
        self.assertEqual({s["idx"]: s["status"] for s in rt.get(mid)["steps"]}[1], "awaiting_approval")
        self.assertIn("no step waiting", rt.reject(mid, 2))
        self.assertEqual({s["idx"]: s["status"] for s in rt.get(mid)["steps"]}[1], "awaiting_approval")
        rt.cancel(mid)


class Inbox(PMCase):
    def _parked(self, app, to="inbox-target"):
        add_test_tools(app)
        mid = app.opmissions.create("send the report", [{"tool": "t.risky", "args": {"to": to}}], specialist="tester",
                                    interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        return mid

    def test_waiting_step_is_listed_and_decided_from_the_box(self):
        app = self.make_app()
        mid = self._parked(app)
        g = _gui(app)
        items = [a for a in g.state()["approvals"] if a.get("kind") == "mission"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], f"mission:{mid}:1")
        self.assertIn(f"mission #{mid}", items[0]["summary"])
        self.assertIn("send the report", items[0]["summary"])
        self.assertGreaterEqual(items[0]["level"], 3)
        self.assertGreaterEqual(g.orb_state()["approvals"], 1)
        r = g.approve({"id": f"mission:{mid}:1", "approve": True})
        self.assertTrue(r["ok"], r)
        self.assertIn("Approved 1 step", r["message"])
        self.assertEqual(app.opmissions.wait(mid, 10), "completed")
        self.assertEqual([a for a in g.state()["approvals"] if a.get("kind") == "mission"], [])

    def test_deny_rejects_only_that_step(self):
        app = self.make_app()
        mid = self._parked(app)
        g = _gui(app)
        r = g.approve({"id": f"mission:{mid}:1", "approve": False})
        self.assertTrue(r["ok"], r)
        self.assertIn("Rejected 1 step", r["message"])
        self.assertNotEqual(app.opmissions.get(mid)["steps"][0]["status"], "awaiting_approval")

    def test_bad_ids_are_refused(self):
        app = self.make_app()
        g = _gui(app)
        for bad in ("mission:1", "mission:a:1", "mission:1:2:3", "mission::"):
            with self.assertRaises(ValueError):
                g.approve({"id": bad, "approve": True})
        r = g.approve({"id": "mission:999:1", "approve": True})
        self.assertFalse(r["ok"])

    def test_finished_missions_leave_the_box(self):
        app = self.make_app()
        mid = self._parked(app)
        app.opmissions.cancel(mid)
        self.assertEqual(app.opmissions.awaiting(), [])


@unittest.skipUnless(HAVE, "playwright is not installed")
class InboxPage(PMCase):
    def test_agent_approval_floats_and_approve_runs_the_step(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        add_test_tools(app)
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        GuiApi(app, hud, on_quit=lambda: None)
        mid = app.opmissions.create("email the summary", [{"tool": "t.risky", "args": {"to": "page-target"}}],
                                    specialist="tester", interactive=False, start=True)
        self.assertEqual(app.opmissions.wait(mid, 10, until={"awaiting_approval"}), "awaiting_approval")
        with sync_playwright() as pw:
            try:
                b = pw.chromium.launch()
            except Exception as e:  # noqa: BLE001
                self.skipTest("Chromium is not available: %s" % str(e)[:80])
            ctx = b.new_context(viewport={"width": 1273, "height": 900})
            ctx.add_cookies([{"name": "pacman_hud", "value": hud.token, "url": f"http://127.0.0.1:{hud.port}"}])
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            box = page.locator("#approvals .appr", has_text="An agent wants to")
            box.wait_for(timeout=8000)
            self.assertIn(f"mission #{mid}", box.inner_text())
            self.assertIn("email the summary", box.inner_text())
            with page.expect_response(lambda r: "/api/app/approve" in r.url, timeout=10000) as resp:
                box.get_by_role("button", name="Approve").click()
            answer = resp.value.text()
            self.assertEqual(resp.value.status, 200, answer)
            self.assertIn("Approved 1 step", answer)
            self.assertEqual(app.opmissions.wait(mid, 10), "completed", answer)
            page.wait_for_function("() => !document.querySelector('#approvals').innerText.includes('An agent wants to')",
                                   timeout=8000)
            b.close()
            self.assertEqual(errs, [])
        print(f"\nAPPROVALS BOX: mission #{mid} approved from the floating box -> completed")

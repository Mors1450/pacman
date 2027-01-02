"""Blueprint 515: a graphical timeline of when each mission step ran, from the journal. Unit check of the spans; then the
real Agents page in Chromium draws a bar per step whose accessible name says the same thing. MOCK test tools."""
import threading
import unittest

from base import PMCase
from test_v90_operator_missions import add_test_tools

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


def two_step_mission(app):
    add_test_tools(app)
    rt = app.opmissions
    mid = rt.create("tidy then fail", [{"tool": "t.once", "args": {"tag": "tl"}},
                                       {"tool": "t.fail", "args": {}, "depends_on": [1]},
                                       {"tool": "t.read", "args": {}, "depends_on": [2]}],
                    specialist="tester", interactive=False, start=True)
    rt.wait(mid, 15)
    return mid


class Spans(PMCase):
    def test_each_step_has_its_own_span(self):
        app = self.make_app()
        mid = two_step_mission(app)
        tl = app.opmissions.timeline(mid)
        steps = {s["step"]: s for s in tl["steps"]}
        self.assertEqual(steps[1]["status"], "done")
        self.assertIsNotNone(steps[1]["start"])
        self.assertGreaterEqual(steps[1]["end"], steps[1]["start"])
        self.assertEqual(steps[2]["status"], "failed")
        self.assertGreaterEqual(steps[2]["start"], steps[1]["end"])          # it waited for step 1
        self.assertIsNotNone(steps[2]["end"])
        self.assertIsNone(steps[3]["start"])                                  # never ran (its dependency failed)
        self.assertIsNone(steps[3]["end"])
        with self.assertRaises(ValueError):
            app.opmissions.timeline(9999)

    def test_running_step_has_no_end_yet(self):
        app = self.make_app()
        gate = threading.Event()
        add_test_tools(app, gate)
        mid = app.opmissions.create("wait", [{"tool": "t.slow", "args": {"tag": "tl"}}], specialist="tester",
                                    interactive=False, start=True)
        self.addCleanup(gate.set)
        for _ in range(100):
            s = app.opmissions.timeline(mid)["steps"][0]
            if s["start"] is not None:
                break
            threading.Event().wait(0.05)
        self.assertIsNotNone(s["start"])
        self.assertIsNone(s["end"])
        gate.set()
        app.opmissions.wait(mid, 10)


@unittest.skipUnless(HAVE, "playwright is not installed")
class OnTheAgentsPage(PMCase):
    def test_bars_drawn_and_named(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        mid = two_step_mission(app)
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
            p.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            p.goto(f"http://127.0.0.1:{hud.port}/app")
            p.evaluate("showTab('agents')")
            p.click(".navset:has([data-tab=agents]) .navhead"); p.click("[data-tab=agents]")   # the rail: open the group, then the page
            tl = p.locator(f"details.optimeline[data-mission='{mid}']")
            tl.wait_for(timeout=15000)
            tl.locator("summary").click()
            tl.locator(".tl-row").nth(2).wait_for(timeout=8000)
            self.assertEqual(tl.locator(".tl-row").count(), 3)
            self.assertEqual(tl.locator(".tl-bar").count(), 2)                 # step 3 never ran: no bar
            self.assertEqual(tl.locator(".tl-bar.tl-done").count(), 1)
            self.assertEqual(tl.locator(".tl-bar.tl-failed").count(), 1)
            names = [tl.locator(".tl-lane").nth(i).get_attribute("aria-label") for i in range(3)]
            self.assertTrue(names[0].startswith("step 1: done, "), names)
            self.assertTrue(names[1].startswith("step 2: failed, "), names)
            self.assertTrue(names[2].startswith("step 3: ") and "not started" in names[2], names)
            w1 = p.evaluate("e => e.getBoundingClientRect().width", tl.locator(".tl-bar").nth(0).element_handle())
            self.assertGreater(w1, 0)                                          # the style really applied (CSP allows CSSOM)
            b.close()
        self.assertEqual(errs, [])
        print(f"\nMISSION TIMELINE: {names}")

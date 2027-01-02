"""Security page > Trust & access (blueprint 454/455): every live grant listed from the real stores, and one switch takes them
all back while the user's own ask/deny rules stay. Unit on the real app + a real-browser two-click revoke."""
import time
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


def seed(app):
    app.permissions.grant("fs.write")                                   # "don't ask again" this session
    app.permissions.set("app.open", "allow")                            # an always-allow setting
    app.permissions.set("fs.delete", "deny")                            # the user's restriction: must survive
    app.grants.issue("fs.move", {"src": "a", "dst": "b"}, "mission:1:step:2")
    app.broker.grant_task_trust("Open Chrome and search for cats", 600)


class TrustCenter(PMCase):
    def test_lists_every_grant_and_revokes_them_all(self):
        from pacman_ai.security import trustview
        app = self.make_app()
        seed(app)
        v = trustview.overview(app)
        self.assertEqual(v["session_tools"], ["fs.write"])
        self.assertIn("app.open", v["always_allow"])
        self.assertEqual([g["tool"] for g in v["step_grants"]], ["fs.move"])
        self.assertEqual(len(v["task_trust"]), 1)
        self.assertIn("fs.delete: deny", v["restrictions"])
        self.assertEqual(v["total"], 4 + len(v["always_allow"]) - 1)
        done = trustview.revoke_all(app, "test")
        self.assertEqual((done["session_tools"], done["step_grants"], done["task_trust"]), (1, 1, 1))
        after = trustview.overview(app)
        self.assertEqual(after["total"], 0)
        self.assertEqual(app.permissions.policy("fs.delete"), "deny")              # restrictions are kept
        self.assertFalse(app.permissions.has_grant("fs.write"))
        self.assertNotIn("missions", done)                                          # without stop_work nothing else stops

    def test_one_click_also_stops_all_agent_work(self):
        """Blueprint 455: the same click stops running/queued missions and agent jobs - without the Emergency Stop lock."""
        import threading
        from pacman_ai.ext.registry import Tool
        from pacman_ai.core import specialists as SP
        from pacman_ai.security import trustview
        app = self.make_app()
        seed(app)
        gate, ran = threading.Event(), []
        SP.SPECIALISTS["trusttest"] = SP.Specialist("trusttest", "Trust test", "tests only", "TEST.", ("trusttest.*",), SP.Budget(6, 20, 120),
                                                    role="windows_operator")
        self.addCleanup(SP.SPECIALISTS.pop, "trusttest", None)
        app.registry.register(Tool("trusttest.slow", "test: blocks until released", {}, lambda: (ran.append(1), gate.wait(20), "ok")[2], 1, "test"))
        app.registry.register(Tool("trusttest.after", "test: must never run", {}, lambda: ran.append("after") or "ran", 1, "test"))
        mid = app.opmissions.create("long job", [{"tool": "trusttest.slow"}, {"tool": "trusttest.after", "depends_on": [1]}],
                                    specialist="trusttest", interactive=False, start=True)
        end = time.time() + 10
        while not ran and time.time() < end:
            time.sleep(0.05)
        done = trustview.revoke_all(app, "test", stop_work=True)
        gate.set()
        self.assertEqual(done["missions"], 1)
        self.assertEqual(app.opmissions.wait(mid, 10), "cancelled")
        time.sleep(0.5)
        self.assertNotIn("after", ran)                                              # the next step never ran
        self.assertFalse(app.guardian.estopped)                                     # Pakman stays usable
        self.assertEqual(trustview.overview(app)["total"], 0)
        entry = [e for e in app.audit.tail(50) if e["kind"] == "trust_revoked_all"][-1]
        self.assertEqual(entry["data"]["missions"], 1)
        self.assertFalse(app.broker.task_trusted("Open Chrome and search for cats"))
        self.assertIsNone(app.grants.consume("fs.move", {"src": "a", "dst": "b"}, "mission:1:step:2"))
        self.assertTrue(any(e.get("kind") == "trust_revoked_all" for e in app.audit.tail(10)))

    @unittest.skipUnless(HAVE, "playwright is not installed")
    def test_two_click_revoke_in_a_real_browser(self):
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
            p.click(".navset:has([data-tab=security]) .navhead"); p.click("[data-tab=security]")   # the rail: open the group, then the page
            p.wait_for_selector("#trust-list .check-row")
            txt = p.inner_text("#trust-list")
            self.assertIn("Don't ask again this session: fs.write", txt)
            self.assertIn("Trusted desktop task", txt)
            p.click("#trust-revoke")
            self.assertTrue(app.broker.task_trusted("Open Chrome and search for cats"))   # first click only arms it
            p.click("#trust-revoke")
            end = time.time() + 10
            while "Revoked" not in p.inner_text("#trust-msg") and time.time() < end:
                time.sleep(0.1)
            self.assertIn("Revoked", p.inner_text("#trust-msg"))
            self.assertIn("of agent work", p.inner_text("#trust-msg"))
            self.assertFalse(app.broker.task_trusted("Open Chrome and search for cats"))
            end = time.time() + 10
            while "Nothing: every risky" not in p.inner_text("#trust-list") and time.time() < end:
                time.sleep(0.1)
            self.assertIn("Nothing: every risky action asks you first", p.inner_text("#trust-list"))
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()

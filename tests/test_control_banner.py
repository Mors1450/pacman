"""Visible desktop-control session (blueprint 121-123) in a REAL browser against the REAL local server: while the screen agent
reports an active session, every page shows who's in control and a Stop button that cancels it. The session events are
published on the real bus the same way ScreenAgent.run publishes them. Skipped without Playwright."""
import time
import unittest

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


class ControlState(PMCase):
    def test_state_follows_the_session_events(self):
        import types
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        g = GuiApi(app, types.SimpleNamespace(state=lambda: {}), on_quit=lambda: None)
        self.assertIsNone(g.control_state())
        app.bus.publish("screen_session", active=True, goal="tidy my windows", started=time.time())
        app.bus.publish("screen_step", step=2, action="click", label="Snap left", ok=True, window="Explorer")
        c = g.control_state()
        self.assertEqual((c["goal"], c["step"], c["doing"]), ("tidy my windows", 2, "Snap left"))
        app.bus.publish("screen_session", active=False, goal="tidy my windows", state="completed", elapsed=3.0)
        self.assertIsNone(g.control_state())


@unittest.skipUnless(HAVE, "playwright is not installed")
class ControlBannerPage(PMCase):
    def test_banner_shows_and_stop_cancels(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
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
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            self.assertTrue(page.locator("#ctl-banner").is_hidden())
            app.bus.publish("screen_session", active=True, goal="open notepad and write a list", started=time.time())
            page.wait_for_selector("#ctl-banner:not([hidden])", timeout=8000)
            if __import__("os").environ.get("PAKMAN_SHOT"):
                page.screenshot(path=__import__("os").environ["PAKMAN_SHOT"])
            self.assertIn("Pakman is controlling your PC: open notepad and write a list", page.inner_text("#ctl-banner"))
            before = app.orchestrator._cancel_gen
            page.click("#ctl-stop")
            end = time.time() + 8
            while app.orchestrator._cancel_gen == before and time.time() < end:
                time.sleep(0.1)
            self.assertGreater(app.orchestrator._cancel_gen, before)            # the screen agent checks this every step
            app.bus.publish("screen_session", active=False, goal="x", state="stopped", elapsed=1.0)
            page.wait_for_selector("#ctl-banner[hidden]", state="attached", timeout=8000)
            self.assertEqual(errs, [])
            b.close()


@unittest.skipUnless(HAVE, "playwright is not installed")
class KeyboardShortcuts(PMCase):
    def test_shortcuts(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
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
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            second = page.eval_on_selector_all("nav .tab", "t => t[1].dataset.tab")
            page.keyboard.press("Alt+2")
            page.wait_for_selector(f"#tab-{second}.on", timeout=5000)
            page.keyboard.press("Control+K")
            # (wait_for_function with a string predicate needs eval, which the app's strict CSP blocks once polling starts)
            page.locator("#jv-ask").wait_for(state="visible", timeout=5000)
            end = time.time() + 5
            while page.evaluate("() => document.activeElement && document.activeElement.id") != "jv-ask" and time.time() < end:
                time.sleep(0.05)
            self.assertEqual(page.evaluate("() => document.activeElement && document.activeElement.id"), "jv-ask")
            page.keyboard.press("Control+/")
            self.assertTrue(page.locator("#kb-help").is_visible())
            self.assertIn("Stop what Pakman is doing", page.inner_text("#kb-help"))
            page.keyboard.press("Escape")
            self.assertTrue(page.locator("#kb-help").is_hidden())
            before = app.orchestrator._cancel_gen
            page.keyboard.press("Control+.")
            end = time.time() + 5
            while app.orchestrator._cancel_gen == before and time.time() < end:
                time.sleep(0.1)
            self.assertGreater(app.orchestrator._cancel_gen, before)
            self.assertEqual(errs, [])
            b.close()


@unittest.skipUnless(HAVE, "playwright is not installed")
class ActivityFilters(PMCase):
    def test_search_and_kind_filter(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.audit.log("scene_start", scene="movie")
        app.audit.log("lan_scan", devices=4, swept=False)
        app.audit.log("download_checked", file="invoice.docm", warning=True)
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
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            page.evaluate("document.querySelector('[data-tab=activity]').click()")
            end = time.time() + 8
            while page.locator("#audit div").count() < 3 and time.time() < end:
                time.sleep(0.1)
            page.fill("#act-q", "invoice")
            self.assertEqual(page.locator("#audit div").count(), 1)
            self.assertIn("download checked", page.inner_text("#audit"))
            page.fill("#act-q", "")
            page.select_option("#act-kind", "lan_scan")
            self.assertEqual(page.locator("#audit div").count(), 1)
            self.assertIn("devices: 4", page.inner_text("#audit"))
            self.assertIn("1 of", page.inner_text("#act-count"))
            self.assertEqual(errs, [])
            b.close()


@unittest.skipUnless(HAVE, "playwright is not installed")
class SettingsSearch(PMCase):
    def test_find_a_setting(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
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
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(f"http://127.0.0.1:{hud.port}/app")
            page.wait_for_selector("#jv-ask")
            page.evaluate("document.querySelector('[data-tab=settings]').click()")
            page.wait_for_selector("#set-q")
            total = page.locator("#set-grid > .card").count()
            page.fill("#set-q", "vault")
            visible = page.locator("#set-grid > .card:not([hidden])")
            self.assertGreaterEqual(visible.count(), 1)
            self.assertLess(visible.count(), total)
            self.assertIn("vault", visible.first.inner_text().lower())
            page.fill("#set-q", "microphone")
            self.assertTrue(page.locator("#set-elsewhere").is_visible())
            page.locator("#set-elsewhere button", has_text="Voice & audio").click()
            page.wait_for_selector("#tab-voice.on", timeout=5000)
            page.evaluate("document.querySelector('[data-tab=settings]').click()")
            page.fill("#set-q", "")
            self.assertEqual(page.locator("#set-grid > .card:not([hidden])").count(), total)
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()

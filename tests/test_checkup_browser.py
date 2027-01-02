"""System page > Windows checkup in a REAL browser against the REAL local server: pressing a button runs the read-only tool
through the registry/Guardian and shows its text. On Windows the real check runs; elsewhere the Windows-only reader is
replaced by a labelled stand-in (MOCK) so only the page wiring is tested. Skipped without Playwright."""
import os
import time
import unittest
from unittest import mock

from base import PMCase

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class CheckupCard(PMCase):
    def test_services_button_shows_the_report(self):
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp import pchealth
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        if os.name != "nt":                                                  # MOCK: Windows-only reader outside Windows
            p = mock.patch.object(pchealth, "services_report", lambda name="": "Windows services look fine: 99 running (stand-in).")
            p.start()
            self.addCleanup(p.stop)
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        from pacman_ai.winapp.gui import GuiApi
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
            page.click("#jv-menu")
            page.click(".navset:has([data-tab=health]) .navhead"); page.click("[data-tab=health]")   # the rail: open the group, then the page
            page.click("#wc-card button[data-tool='system.services']")
            end = time.time() + 90
            while not page.inner_text("#wc-out").strip() and time.time() < end:
                time.sleep(0.2)
            out = page.inner_text("#wc-out")
            self.assertRegex(out, r"^Windows services( look fine|:)")
            self.assertTrue(page.locator("#wc-all").is_enabled())
            if os.environ.get("PAKMAN_SHOT"):
                page.evaluate("document.getElementById('wc-card').scrollIntoView()"); time.sleep(0.5); page.screenshot(path=os.environ["PAKMAN_SHOT"])
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()

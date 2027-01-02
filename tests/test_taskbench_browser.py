"""Health > Task benchmark > Compare AI models in a REAL browser against the REAL local server: the local model is listed as free,
ticking it and pressing Compare stores a model run that appears in Recent runs. The model is a labelled scripted stand-in
(tests/base.Scripted); everything else is the real app. Skipped without Playwright."""
import unittest
from pathlib import Path

import json

from base import PMCase, Scripted

try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:  # noqa: BLE001
    HAVE = False


@unittest.skipUnless(HAVE, "playwright is not installed")
class CompareModelsPage(PMCase):
    def test_tick_a_model_compare_and_see_it_in_history(self):
        import time
        from pacman_ai.interface.hud import HudServer
        from pacman_ai.winapp.gui import GuiApi
        app = self.make_app()
        app.voice = None
        app.cfg.set("hud.allow_actions", True)
        fake = Scripted([])                                                    # MOCK local model: always picks app.open notepad
        fake.complete = lambda *a, **k: json.dumps({"tool": "app.open", "args": {"name": "notepad"}})
        fake.last_model = "fake-8b"
        app.router.backends = {"ollama": fake, "offline": app.router.backends["offline"]}
        hud = HudServer(app, port=0)
        hud.start()
        self.addCleanup(hud.stop)
        g = GuiApi(app, hud, on_quit=lambda: None)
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
            p.click(".navset:has([data-tab=health]) .navhead"); p.click("[data-tab=health]")   # the rail: open the group, then the page
            p.wait_for_selector("#tb-targets .tb-pick")
            self.assertIn("ollama: fake-8b (local, free)", p.inner_text("#tb-targets"))
            self.assertTrue(p.locator("#tb-paid-row").is_hidden())             # no paid model ticked -> no paid consent box
            p.check("#tb-targets .tb-pick")
            p.click("#tb-models-run")
            end = time.time() + 60
            while "ollama:fake-8b" not in p.inner_text("#tb-history") and time.time() < end:
                time.sleep(0.2)
            self.assertIn("ollama:fake-8b", p.inner_text("#tb-history"), f"state={g.taskbench} prog={p.inner_text('#tb-prog')!r}")
            self.assertIn("fake-8b", p.inner_text("#tb-models"))
            self.assertEqual(errs, [])
            b.close()


if __name__ == "__main__":
    unittest.main()
